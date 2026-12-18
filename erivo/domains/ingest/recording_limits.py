MIB = 1024**2
RECORDING_HEADER_BYTES = 4096
RECORDING_DECODED_BYTES = 8 * MIB

RECORDING_ITEM_LIMITS = {
    "replay_event": MIB,
    "replay_recording": RECORDING_DECODED_BYTES,
    "profile": 5 * MIB,
    "profile_chunk": 5 * MIB,
}
