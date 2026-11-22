import binascii
import hmac
import io
import math
import re
import wave
from array import array
from functools import lru_cache

from serve import error, reply, run

RATE = 16000
SYMBOL = 64
BIN = 7
PILOT = (0, 2, 3, 2, 1, 0, 3, 1, 2, 2, 0, 1, 3, 3, 2, 0, 1, 3, 2, 1)
TURNS = (0, 3, 1, 2)
PRIME, DEGREE_COUNT, COLUMNS = 257, 8, 6
WAVES = tuple(tuple(math.cos(2 * math.pi * BIN * j / SYMBOL + turn * math.pi / 2)
                    for j in range(SYMBOL)) for turn in range(4))


def frame(tag, x, source):
    payload = bytearray(tag + bytes([x]))
    for column in range(COLUMNS):
        value = 0
        for degree in reversed(range(DEGREE_COUNT)):
            value = (value * x + source[degree * COLUMNS + column]) % PRIME
        payload.extend(value.to_bytes(2, "big"))
    payload.extend(binascii.crc_hqx(payload, 0xFFFF).to_bytes(2, "big"))
    return bytes(payload)


def tapes(rng, tag, source):
    indices = rng.sample(range(1, PRIME - 1), 13)
    failures = set(rng.sample(indices, 4))
    packets = []
    for x in indices:
        packet = bytearray(frame(tag, x, source))
        if x in failures:
            packet[rng.randrange(3, len(packet) - 2)] ^= 1 << rng.randrange(8)
        packets.append(bytes(packet))
    worker = tag[0] ^ 0x80
    other = bytes((worker, tag[1]))
    spare = rng.randbytes(DEGREE_COUNT * COLUMNS)
    for x in rng.sample(indices, 4):
        packets.append(frame(other, x, spare))
    rng.shuffle(packets)

    message = [0] * rng.randrange(1500, 2800)
    for packet in packets:
        message.extend([0] * rng.randrange(220, 1050))
        phase, strength = rng.randrange(4), rng.randrange(1220, 1940)
        turns = [*PILOT, *(TURNS[(byte >> bit) & 3] for byte in packet for bit in (6, 4, 2, 0))]
        message.extend(round(strength * point) for point in WAVES[phase])
        for turn in turns:
            phase = (phase + turn) % 4
            message.extend(round(strength * point) for point in WAVES[phase])
    message.extend([0] * 3000)
    return message


@lru_cache(maxsize=40)
def dossier(case):
    rng = case.rng()
    tag = rng.randbytes(2)
    source = rng.randbytes(DEGREE_COUNT * COLUMNS)
    return {"callsign": tag.hex(), "take": f"/takes/{case.token}/recording.wav"}, source


@lru_cache(maxsize=12)
def recording(case):
    ticket, source = dossier(case)
    rng = case.rng(b"recording")
    hidden = tapes(rng, bytes.fromhex(ticket["callsign"]), source)
    delay = rng.randrange(2, 12)
    gain = rng.randrange(62, 121)
    samples = array("h")
    original = [0] * delay
    harmonics = [round(1200 * math.sin(2 * math.pi * t / 159)
                       + 930 * math.sin(2 * math.pi * t / 101)
                       + 650 * math.sin(2 * math.pi * t / 251)) for t in range(RATE)]
    phase = 0
    strength = 2800
    for tick in range(len(hidden) + delay):
        if tick % SYMBOL == 0:
            phase, strength = rng.randrange(4), rng.randrange(2650, 6100)
        left = (harmonics[tick % RATE] + round(WAVES[phase][tick % SYMBOL] * strength)
                + rng.randrange(-1380, 1381))
        original.append(left)
        elapsed = tick - delay
        right = round(original[tick] * gain / 100) + rng.randrange(-128, 129)
        if elapsed >= 0:
            right += hidden[elapsed]
        samples.extend((left, right))
    result = io.BytesIO()
    with wave.open(result, "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(samples.tobytes())
    return result.getvalue()


class NullChoir:
    NAME = "NullChoir"
    RESOURCE = "takes"

    def describe(self, case):
        return dossier(case)[0]

    def read(self, case, name, _headers, _method):
        if name != "recording.wav":
            return error("Катушка не найдена.", 404)
        return reply(recording(case), content_type="audio/wav")

    def accept(self, case, answer):
        return (
            re.fullmatch(r"[0-9a-f]{96}", answer) is not None
            and hmac.compare_digest(answer, dossier(case)[1].hex())
        )


if __name__ == "__main__":
    run(NullChoir())
