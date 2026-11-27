"""What every new asset gets, wherever it is created: its label ID (docs/label-ids.md) and, if it is an electrical
device with a mains plug, the inspection duty (docs/logbook.md). Every way to create an asset asks for both (the forms
LabelIdChoiceForm and InspectionDutyChoiceForm, or a scanned label) and calls complete():

- a new asset (asset_views.CreateAssetView),
- the first asset of a new serialized item (views.CreateItemView),
- capturing with a pre-printed label (label_ids.views.ClaimView),
- a bulk item that becomes a serialized item (asset_views.serialize),
- the admin (admin.AssetAdmin).
"""
from . import logbook
from .label_ids import services


def complete(asset, user, *, electrical, label_code=None):
    """Right after `asset` was saved, in the same transaction: its label ID (`label_code`: a pre-printed one, else a
    new one) and, if `electrical`, the inspection duty of LOGBOOK_ELECTRICAL_TOPIC, due right away. Returns the label
    ID; raises services.LabelIdError (then the transaction is to be rolled back: nothing was claimed)."""
    lid = services.claim(label_code, asset, user) if label_code else services.generate_and_claim(asset, user)
    if electrical:
        logbook.start_inspection_duty(asset, user)
    return lid
