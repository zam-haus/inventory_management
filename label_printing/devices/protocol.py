"""What the server and a print agent tell each other by name (docs/label-printing.md), kept once: the server's
models (PrintJob.Status, PrintJob.Command) and the agent (agent.py, devices/run.py, the display) both use these.
Standard library only, as all of the agent."""

# A job's states (PrintJob.Status); a result the agent reports is one of DONE, SENT and FAILED.
WAITING, PROCESSING, DONE, SENT, FAILED, EXPIRED = "waiting", "processing", "done", "sent", "failed", "expired"
FINISHED = (DONE, SENT, FAILED, EXPIRED)

# What the server asks of a job the agent prints (PrintJob.Command), and of a held printer (RESUME).
PAUSE, RESUME, ABORT = "pause", "resume", "abort"

# The codes a printer or sending to it ends a job or a status with (devices/brother.py, zebra.py, run.py). The
# server explains each (messages.MESSAGES), the display shows each in a few words (station.ERRORS).
PRINTER_ERRORS = (
    # Brother P-touch
    "no_media", "end_of_media", "cutter_jam", "weak_batteries", "high_voltage_adapter", "wrong_media",
    "communication_error", "cover_open", "overheating", "wrong_tape",
    # Zebra
    "paper_out", "paused", "head_open", "wrong_length", "ribbon_out", "temperature",
    # Both
    "buffer_full", "system_error", "printer_error", "unreachable", "no_response", "write_failed", "connection_lost",
    "no_confirmation", "printing", "aborted",
)


def version_at_least(version, wanted):
    """Whether an agent's version ("6.4", as it reports it) is `wanted` ((6, 4), or (6,) for any 6.x) or later."""
    try:
        return tuple(int(part) for part in str(version).split(".")[:len(wanted)]) >= tuple(wanted)
    except ValueError:
        return False
