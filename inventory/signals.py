"""Signals for optional apps (e.g. maps) that follow what happens in the inventory without it knowing them."""
from django.db import transaction
from django.dispatch import Signal

# A location got another parent, or an asset another location (also when disposed: then the new one is
# None). Sent with sender=the model class, inside the saving transaction, with:
#   instance:    the saved location or asset
#   old_parent:  pk of the location it was in before (None if it was nowhere)
#   context:     what the view attached as instance.move_context before saving (e.g. request.POST), else {}
moved = Signal()


def send_moved(instance, old_parent):
    """Sends `moved` once for this save; the move context is used up with it."""
    context = instance.__dict__.pop("move_context", None) or {}
    moved.send(sender=type(instance), instance=instance, old_parent=old_parent, context=context)


# A label ID was assigned to an item, location, asset or URL (a reserved one claimed, or a new one given). Sent with
# sender=LabelId once the transaction has committed, so with everything the same save gave the object (e.g. a new
# asset's inspection duty), with:
#   label_id:  the assigned LabelId
# A receiver that fails is logged (send_robust), never raised: the label is assigned by then.
label_assigned = Signal()


def send_label_assigned(lid):
    transaction.on_commit(lambda: label_assigned.send_robust(sender=type(lid), label_id=lid))
