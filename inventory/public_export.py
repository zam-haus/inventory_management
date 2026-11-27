"""Export of the inventory for development databases, safe to publish.

Every model is either exported (EXPORTED_MODELS) or excluded (EXCLUDED_MODELS); a new model
stops the export until it is listed. Of an exported model, every field is kept except those
listed under "replace". A field that looks personal (a reference to a user account, or a name
with owner, contact, actor, note, email, phone, user, … in it; see looks_personal) stops the
export until it is replaced or, if visitors see it on the website anyway, listed under
"public" (see docs/data-export.md).

Kept is what the website shows to anonymous visitors anyway, plus non-personal internals.
User accounts are not exported; references to them are cleared, recorded names and
contact details replaced.
"""
import io
import json
import re
import tarfile
import time
from collections import defaultdict
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import serializers
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.db.models import UniqueConstraint
from django.db.migrations.loader import MigrationLoader
from django.utils import timezone

from . import markdown

FORMAT_VERSION = 1
REDACTED = "[redacted]"

# Models that are not exported at all, with the reason.
EXCLUDED_MODELS = {
    "accounts.user": "personal data; developers create their own accounts",
    "admin.logentry": "who changed what in the admin",
    "sessions.session": "login sessions",
    "inventory.labelidaccess": "who scanned which label when",
    "inventory.cleanupimport": "uploaded cleanup proposals, who uploaded and applied them",
    "auth.permission": "created by migrate",
    "contenttypes.contenttype": "created by migrate",
    "thumbnail.kvstore": "thumbnail cache, rebuilt on demand",
    "label_printing.printer": "addresses in the local network; each installation sets up its own printers",
    "label_printing.printagent": "access tokens of the print agents",
    "label_printing.printjob": "who printed what when",
    "label_printing.lastlabel": "which template was chosen for each location, this installation's choices",
    "label_printing.labelstock": "label catalog, filled by migrations; local entries are configuration",
    "label_printing.ribbon": "ribbon catalog, filled by migrations; local entries are configuration",
    "inventory.logbookentry": "logbooks are for members only (inventory.view_logbookentry)",
    "inventory.logbookfile": "files of logbook entries, for members only like the logbooks",
}


def cleared(row):
    return None


def emptied(row):
    return ""


def redacted_if(*fields):
    """The placeholder where any of these fields was set, so that e.g. 'has another owner' stays visible."""
    return lambda row: REDACTED if any(row[f] for f in fields) else ""


def current_permissions(row):
    """Without permissions of removed models, which migrate does not create on import."""
    return [key for key in row["permissions"] if apps.get_containing_app_config(key[1])
            and apps.all_models[key[1]].get(key[2]) is not None]


# Per model: the replaced fields (function of the original row), the fields that look personal but
# are public ("public"), and optionally a queryset filter for the exported rows. Other fields are kept.
# "files": the uploaded files of a row (function of the exported row) that travel in the archive (media/…):
# public ones a development system cannot load from the site (remote_media.py), e.g. floor plans (maps/apps.py).
EXPORTED_MODELS = {
    "auth.group": {"replace": {"permissions": current_permissions}},
    # The teams' addresses (e.g. mailing lists) are where the logbook notifies them.
    "accounts.team": {"replace": {"emails": emptied}},
    "inventory.category": {},
    "inventory.barcodetype": {},
    "inventory.measurementunit": {},
    "inventory.locationlabeltemplate": {},
    "inventory.labeltemplaterule": {},  # which subjects the templates are meant for
    "label_printing.labelimage": {},  # images for the templates
    "inventory.locationtype": {},
    "inventory.locationaxis": {},
    "inventory.location": {},
    "inventory.locationnumberrange": {},
    # Codes are public like the locations' own; the note is free text from the admin.
    "inventory.locationformercode": {"replace": {"note": emptied}},
    "inventory.item": {"replace": {"last_purchase_price": cleared}},  # internal
    "inventory.itemlocation": {},
    "inventory.itembarcode": {},
    "inventory.itemimage": {},
    "inventory.itemfile": {
        "replace": {},
        "filter": {"internal": False},  # internal documents: invoices, anything with personal data
    },
    "inventory.asset": {
        "public": "notes disposal_note",  # shown on the asset's page
        "replace": {
            "purchase_price": cleared,  # internal
            "responsible_user": cleared,
            "owner_user": cleared,
            "owner_first_name": redacted_if("owner_user", "owner_first_name", "owner_contact"),
            "owner_contact": emptied,
        },
    },
    # Who changed something, owners and internal values stay out; so does the name of an internal file.
    "inventory.changelog": {
        "replace": {
            "actor": cleared,
            "actor_name": redacted_if("actor", "actor_name"),
            "note": emptied,
            "changes": lambda row: [change for change in row["changes"]
                                    if not change.get("internal") and not change["field"].startswith("owner")],
            "subject_label": lambda row: REDACTED if row["details"].get("internal") else row["subject_label"],
        },
        "exclude": {"subject_type": "logbookentry"},  # what logbook entries said: members only, like the logbooks
    },
    # Topic templates of the logbook: checklists, nothing personal.
    "inventory.logbooktemplate": {"replace": {}},
    # Shown in the texts that embed them; those only logbook entries embed are for members only, like the logbooks.
    "inventory.markdownimage": {
        "replace": {"uploaded_by": cleared},
        "keep": lambda image: markdown.is_used(image, leaving_out=("inventory.LogbookEntry",)),
    },
    "inventory.labelid": {
        "replace": {"note": emptied, "created_by": cleared, "assigned_by": cleared, "retired_by": cleared},
    },
}

# Parts of field names that suggest personal data (or secrets); such fields need a decision above.
PERSONAL_WORDS = ("owner", "contact", "actor", "note", "email", "mail", "phone", "user", "person", "address",
                  "password", "token", "secret")


class UnreviewedData(Exception):
    pass


def publishable(label, field):
    """Whether the export keeps this field as it is: its model is exported and the field not replaced.
    The search finds only such fields (inventory/search/fields.py)."""
    spec = EXPORTED_MODELS.get(label)
    return spec is not None and field not in spec.get("replace", {})


def export_filter(label):
    """The export's filter for the rows of this model, e.g. no internal files; {} for all rows."""
    return dict(EXPORTED_MODELS.get(label, {}).get("filter", {}))


def serialized_fields(model):
    """The field names Django's serializers write for this model."""
    return {f.name for f in model._meta.local_fields if f.serialize and not f.primary_key} | {
        f.name for f in model._meta.local_many_to_many if f.serialize}


def looks_personal(model, name):
    """A reference to a user account, or a name that suggests personal data (PERSONAL_WORDS)."""
    field = model._meta.get_field(name)
    if field.is_relation and field.related_model is not None and \
            field.related_model._meta.label_lower == settings.AUTH_USER_MODEL.lower():
        return True
    name = name.lower()
    return name.endswith("_by") or any(word in name for word in PERSONAL_WORDS)


def check_review():
    """Raise UnreviewedData unless every model is listed above and every field that looks personal is
    replaced or marked public."""
    problems = []
    for model in apps.get_models():
        label = model._meta.label_lower
        if model._meta.proxy or label in EXCLUDED_MODELS:
            continue
        spec = EXPORTED_MODELS.get(label)
        if spec is None:
            problems.append(f"model {label} is neither exported nor excluded")
            continue
        fields = serialized_fields(model)
        reviewed = set(spec.get("public", "").split()) | set(spec.get("replace", {}))
        for name in sorted(fields - reviewed):
            if looks_personal(model, name):
                problems.append(f"field {label}.{name} looks personal: replace it, or mark it public")
        for name in sorted(reviewed - fields):
            problems.append(f"field {label}.{name} no longer exists")
    if problems:
        raise UnreviewedData(problems)


def exported_models():
    models = [apps.get_model(label) for label in EXPORTED_MODELS]
    by_app = {}
    for model in models:
        by_app.setdefault(model._meta.app_config, []).append(model)
    return serializers.sort_dependencies(by_app.items(), allow_cycles=True)


def export_rows():
    check_review()
    rows = []
    for model in exported_models():
        spec = EXPORTED_MODELS[model._meta.label_lower]
        replace = spec.get("replace", {})
        queryset = model._base_manager.filter(**spec.get("filter", {})).exclude(**spec.get("exclude", {})).order_by("pk")
        if keep := spec.get("keep"):  # what a query cannot ask
            queryset = [instance for instance in queryset if keep(instance)]
        for row in serializers.serialize("python", queryset, use_natural_foreign_keys=True,
                                         use_natural_primary_keys=True):
            original = row["fields"]
            row["fields"] = {name: replace[name](original) if name in replace else value
                             for name, value in original.items()}
            rows.append(row)
    return rows


# A full copy (export_public_data --full) for the team's own test systems, which may hold personal data: never to be
# published or passed on (docs/data-export.md). Every model but these, which migrate makes or which are caches and
# sessions; unmanaged tables (GeoDjango's) neither.
NOT_COPIED = {"sessions.session", "contenttypes.contenttype", "auth.permission", "thumbnail.kvstore"}


def full_rows():
    """Every row of every model (but NOT_COPIED) as it is, for a full copy."""
    by_app = {}
    for model in apps.get_models():
        if model._meta.proxy or not model._meta.managed or model._meta.label_lower in NOT_COPIED:
            continue
        by_app.setdefault(model._meta.app_config, []).append(model)
    rows = []
    for model in serializers.sort_dependencies(by_app.items(), allow_cycles=True):
        # Permissions of models removed since (migrate does not create them on import) are left out, as for groups.
        permissions = [field.name for field in model._meta.local_many_to_many
                       if field.related_model._meta.label_lower == "auth.permission"]
        for row in serializers.serialize("python", model._base_manager.order_by("pk"),
                                         use_natural_foreign_keys=True, use_natural_primary_keys=True):
            for name in permissions:
                row["fields"][name] = current_permissions({"permissions": row["fields"][name]})
            rows.append(row)
    return rows


def media_names(rows):
    """Names of the uploaded files the exported rows refer to."""
    file_fields = {}
    for label in EXPORTED_MODELS:
        model = apps.get_model(label)
        file_fields[label] = [f.name for f in model._meta.local_fields if f.get_internal_type() == "FileField"]
    names = set()
    for row in rows:
        fields = row["fields"]
        names.update(fields[name] for name in file_fields[row["model"]] if fields[name])
    return sorted(names)


def archived_files(rows):
    """Names of the files that travel in the archive (the models' "files"), each once."""
    names = []
    for row in rows:
        if files := EXPORTED_MODELS.get(row["model"], {}).get("files"):
            names.extend(name for name in files(row["fields"]) if name)
    return list(dict.fromkeys(names))


MEDIA_FOLDER = "media/"  # the archived files' folder in an export


def iter_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from iter_strings(item)


def possible_personal_data(rows):
    """(model, pk, field, match) where kept text contains a user's name, username or email."""
    terms = set()
    for user in get_user_model()._base_manager.all():
        terms.update(t for t in (user.email, user.username) if len(t or "") >= 5)
        if user.first_name and user.last_name:
            terms.add(f"{user.first_name} {user.last_name}")
    if not terms:
        return []
    pattern = re.compile(r"\b(%s)\b" % "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)),
                         re.IGNORECASE)
    found = []
    for row in rows:
        for name, value in row["fields"].items():
            for text in iter_strings(value):
                match = pattern.search(text)
                if match:
                    found.append((row["model"], row.get("pk"), name, match.group()))
                    break
    return found


def latest_migrations():
    """The newest migration of each app, as the code knows them ("app.name")."""
    return sorted(f"{app}.{name}" for app, name in MigrationLoader(connection).graph.leaf_nodes())


def installed(app_label):
    return any(config.label == app_label for config in apps.get_app_configs())


def migration_problem(latest):
    """Why an export made with these latest migrations does not fit this database, or None. Apps this installation
    leaves out (e.g. maps) do not count: their rows are not imported (importable)."""
    loader = MigrationLoader(connection)
    nodes = [tuple(name.split(".", 1)) for name in latest]
    nodes = [(app, name) for app, name in nodes if installed(app)]
    unknown = [f"{app}.{name}" for app, name in nodes if (app, name) not in loader.graph.nodes]
    if unknown:
        return ("The export is from a newer version of the code. Update it (git pull), run migrate, "
                "then import again. Unknown migrations: " + ", ".join(unknown))
    if any(node not in loader.applied_migrations for node in nodes):
        return "Run migrate first."
    return None


def importable(rows):
    """The rows of the apps this installation has: an export with maps goes into a database without them, too."""
    return [row for row in rows if installed(row["model"].split(".", 1)[0])]


def unique_keys(model):
    """The fields whose values are unique together in the model's table, besides the primary key: unique fields,
    unique_together, unconditional UniqueConstraints of fields."""
    opts = model._meta
    keys = [(field,) for field in opts.concrete_fields if field.unique and not field.primary_key]
    keys += [tuple(opts.get_field(name) for name in names) for names in opts.unique_together]
    keys += [tuple(opts.get_field(name) for name in constraint.fields) for constraint in opts.constraints
             if isinstance(constraint, UniqueConstraint) and constraint.fields
             and constraint.condition is None and not constraint.expressions]
    return keys


def move_row(model, old, new):
    """Give a row another primary key, and every foreign key to it (also those of many-to-many tables) the new
    one. Foreign key constraints are checked at the end of the transaction."""
    for related in apps.get_models(include_auto_created=True):
        for field in related._meta.concrete_fields:
            if field.is_relation and field.related_model is model and field.target_field.primary_key:
                related._base_manager.filter(**{field.attname: old}).update(**{field.attname: new})
    model._base_manager.filter(pk=old).update(**{model._meta.pk.attname: new})


def make_room(rows):
    """Rows the migrations made in the empty database (location types, label templates, …) that the export brings
    under another primary key with the same unique values, e.g. the location type "Tisch": inventory 0056 makes it
    as pk 1, in production it is pk 15. Each moves to the export's primary key, together with what points to it
    (e.g. its map settings), so the export updates it in place instead of colliding; if that key is taken, it goes.
    Rows without a primary key are matched by their natural key anyway. Returns (moved, removed)."""
    by_model = defaultdict(list)
    for row in rows:
        if row.get("pk") is not None:
            by_model[row["model"]].append(row)
    moved = removed = 0
    for label, model_rows in by_model.items():
        model = apps.get_model(label)
        manager = model._base_manager
        if not manager.exists():
            continue
        for key in unique_keys(model):
            names = [field.attname for field in key]
            existing = {tuple(values[:-1]): values[-1] for values in manager.values_list(*names, "pk")}
            for row in model_rows:
                raw = [row["fields"].get(field.name) for field in key]
                if any(value is None or isinstance(value, (list, dict)) for value in raw):
                    continue  # NULLs never collide; natural foreign keys are not compared
                values = tuple(field.to_python(value) for field, value in zip(key, raw))
                pk = model._meta.pk.to_python(row["pk"])
                found = existing.get(values)
                if found is None or found == pk:
                    continue
                if manager.filter(pk=pk).exists():
                    manager.filter(pk=found).delete()
                    removed += 1
                else:
                    move_row(model, found, pk)
                    moved += 1
                existing[values] = pk
    return moved, removed


def write_export(target, rows, full=False):
    """Write data.json and export-info.json to a directory or, for a target ending in .tar, to a tar
    archive, with the archived files (archived_files) in media/. Photos and documents are not part of it (development
    systems load them, remote_media.py)."""
    from django.core.files.storage import default_storage
    target = Path(target)
    info = {
        "format": FORMAT_VERSION,
        "created_at": timezone.now(),
        "rows": {label: sum(1 for row in rows if row["model"] == label)
                 for label in sorted({row["model"] for row in rows} if full else EXPORTED_MODELS)},
        "excluded": sorted(NOT_COPIED) if full else EXCLUDED_MODELS,
        "migrations": latest_migrations(),
        # With personal data: for the team's own test systems only (import_public_data makes it act on nothing).
        "full": full,
    }
    archived = [] if full else archived_files(rows)  # a full copy's files come by rsync (ops/pull-from-prod.sh)
    documents = {
        "data.json": json.dumps(rows, cls=DjangoJSONEncoder, indent=1, ensure_ascii=False),
        "export-info.json": json.dumps(info, cls=DjangoJSONEncoder, indent=1),
    }
    if target.suffix == ".tar":
        with tarfile.open(target, "x") as tar:
            for name, text in documents.items():
                data = text.encode()
                member = tarfile.TarInfo(name)
                member.size, member.mtime, member.mode = len(data), int(time.time()), 0o644
                tar.addfile(member, io.BytesIO(data))
            for name in archived:
                with default_storage.open(name) as file:
                    data = file.read()
                member = tarfile.TarInfo(MEDIA_FOLDER + name)
                member.size, member.mtime, member.mode = len(data), int(time.time()), 0o644
                tar.addfile(member, io.BytesIO(data))
    else:
        target.mkdir(parents=True)
        for name, text in documents.items():
            (target / name).write_text(text)
        for name in archived:
            path = target / MEDIA_FOLDER / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with default_storage.open(name) as file:
                path.write_bytes(file.read())
