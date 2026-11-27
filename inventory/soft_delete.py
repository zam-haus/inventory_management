from collections import Counter

from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.dispatch import Signal
from django.utils.translation import gettext_lazy as _


# Sent after a record was marked deleted (the update sends no post_save), with sender, instance and using.
soft_deleted = Signal()


class SoftDeleteQuerySet(models.QuerySet):
    def delete(self):
        """Process each selected record once, resolving deletion dependencies."""
        if self.query.is_sliced or self._fields is not None:
            raise TypeError("Cannot delete a sliced or values queryset.")
        self._for_write = True
        with transaction.atomic(using=self.db):
            # A join can yield the same record twice. Never turn a single bulk
            # deletion into both a soft and a permanent deletion of that record.
            pending = list(self.model.objects.using(self.db).filter(
                pk__in=self.values("pk"),
            ).select_for_update(of=("self",)).order_by("pk"))
            counts = Counter()
            while pending:
                progress = False
                error = None
                for obj in pending[:]:
                    try:
                        obj.validate_deletion(hard=obj.is_deleted)
                    except ValidationError as blocked:
                        error = blocked
                        continue
                    _count, details = obj.delete(using=self.db)
                    counts.update(details)
                    pending.remove(obj)
                    progress = True
                if not progress:
                    raise error
            self._result_cache = None
            return sum(counts.values()), dict(counts)


class ActiveManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class SoftDeleteModel(models.Model):
    """Records that are kept when deleted: soft_delete() marks them (hidden from `.active` and the pages, with their
    history), hard_delete() removes them for good. Django's delete(), as the admin and querysets use it, does the one
    and then the other: the first time soft, the second for good. Code that means one of them says which."""
    is_deleted = models.BooleanField(_("deleted"), default=False, db_index=True)
    objects = models.Manager.from_queryset(SoftDeleteQuerySet)()
    active = ActiveManager()

    class Meta:
        abstract = True

    def validate_deletion(self, *, hard=False, soft_ids=(), hard_ids=()):
        """Override to protect relations; selected IDs aid admin confirmation."""

    def _locked(self, using):
        """The stored record, locked until the transaction ends."""
        if self.pk is None:
            raise ValueError("Cannot delete an object without a primary key.")
        return type(self).objects.using(using).select_for_update().get(pk=self.pk)

    def soft_delete(self, using=None):
        """Marks it deleted; one that is already stays as it is. Returns (count, details) like delete()."""
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            current = self._locked(using)
            if current.is_deleted:
                self.is_deleted = True
                return 0, {}
            current.validate_deletion(hard=False)
            type(self).objects.using(using).filter(pk=self.pk).update(is_deleted=True)
            self.is_deleted = True
            soft_deleted.send(sender=type(self), instance=self, using=using)
            return 1, {self._meta.label: 1}

    def hard_delete(self, using=None, keep_parents=False):
        """Removes it from the database, whether it was marked deleted before or not."""
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            current = self._locked(using)
            current.validate_deletion(hard=True)
            result = super(SoftDeleteModel, current).delete(using=using, keep_parents=keep_parents)
            self.pk = current.pk
            return result

    def delete(self, using=None, keep_parents=False):
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            if self._locked(using).is_deleted:
                return self.hard_delete(using=using, keep_parents=keep_parents)
            return self.soft_delete(using=using)
