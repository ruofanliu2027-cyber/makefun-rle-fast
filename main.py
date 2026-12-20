import os

os.umask(0o022)

# b"<letter><count>" chunks for short runs (boundary path).
_SMALL = [[bytes((c, 48 + k)) for k in range(10)] for c in range(97, 123)]
# Digit-slot table indexed by c = min(run_length - 1, 128) at a run end:
# c < 9 -> the digit itself; 9 <= c < 127 -> placeholder byte c + 128
# (later replaced by the decimal length); c >= 127 -> 255 marker.
_DIG_T = bytes((49 + i) if i < 9 else (i + 128 if i < 127 else 255)
               for i in range(256))
# Bytes to delete when isolating placeholder bytes from an encoding.
_NOT_PH = bytes(b for b in range(137))


def _plain(data):
    out = bytearray()
    append = out.append
    extend = out.extend
    prev = -1
    run = 0
    for c in data:
        if c == prev:
            run += 1
        else:
            if run:
                append(prev)
                if run < 10:
                    append(48 + run)
                else:
                    extend(str(run).encode())
            prev = c
            run = 1
    if run:
        append(prev)
        if run < 10:
            append(48 + run)
        else:
            extend(str(run).encode())
    return bytes(out)


def _interleave(data, d):
    """Mostly length-1 runs: interleave '1's, then patch the long runs."""
    n = len(data)
    buf = bytearray(2 * n)
    buf[0::2] = data
    buf[1::2] = b"1" * n
    if 0 not in d:
        return bytes(buf)
    mv = memoryview(buf)
    parts = []
    append = parts.append
    last = 0
    pos = 0
    find = d.find
    while True:
        z = find(0, pos)
        if z < 0:
            break
        s = z
        while s > last and d[s - 1] == 0:
            s -= 1
        e = z + 1
        while e < n and d[e - 1] == 0:
            e += 1
        append(mv[last * 2:s * 2])
        append(bytes((data[s],)) + str(e - s).encode())
        last = e
        pos = e
    append(mv[last * 2:])
    return b"".join(parts)


def _boundary(data, runend):
    """Few runs: walk run ends with bytes.find (C-speed scans)."""
    parts = []
    append = parts.append
    small = _SMALL
    start = 0
    find = runend.find
    while True:
        e = find(1, start)
        if e < 0:
            break
        run = e - start + 1
        c = data[start]
        if run < 10:
            append(small[c - 97][run])
        else:
            append(bytes((c,)) + str(run).encode())
        start = e + 1
    return b"".join(parts)


def _fixup(out, fbytes, runend):
    """Replace the placeholder digit of flagged runs with the true length.

    out holds exactly 2 bytes per run; fbytes has 1 at each flagged run
    end (a data index); runend has 1 at every run end.
    """
    mv = memoryview(out)
    parts = []
    append = parts.append
    last = 0
    prev_e = -1
    rank = 0
    pos = 0
    find = fbytes.find
    while True:
        e = find(1, pos)
        if e < 0:
            break
        rank += runend.count(1, prev_e + 1, e + 1)
        length = e - runend.rfind(1, 0, e)
        append(mv[last:2 * rank - 1])
        append(str(length).encode())
        last = 2 * rank
        prev_e = e
        pos = e + 1
    append(mv[last:])
    return b"".join(parts)


def encode(data):
    n = len(data)
    if n < 4096:
        return _plain(data)
    x = int.from_bytes(data, "little")
    dint = x ^ (x >> 8)          # byte i = data[i] ^ data[i+1]; 0 = run goes on
    d = dint.to_bytes(n, "little")

    # Sample the continuation rate; near-zero means interleaving wins.
    if n <= 49152:
        sample_zeros = d.count(0)
        sample_len = n
    else:
        mid = n // 2 - 8192
        sample_zeros = (d[:16384].count(0) + d[mid:mid + 16384].count(0)
                        + d[n - 16384:].count(0))
        sample_len = 49152
    if sample_zeros * 200 < sample_len:
        return _interleave(data, d)

    ones = int.from_bytes(b"\x01" * n, "little")
    highs = ones << 7
    # d bytes are < 32 (xor of two lowercase letters) except the last,
    # so adding 0x7f per byte sets the high bit exactly at run ends,
    # with no carries between bytes.
    runend01 = ((dint + ones * 127) & highs) >> 7
    cont = ones ^ runend01       # 1 where a run continues
    runend_ff = runend01 * 255   # 0xff at run ends, 0 elsewhere
    if runend01.bit_count() < 25000:
        return _boundary(data, runend01.to_bytes(n, "little"))

    letters = (x & runend_ff).to_bytes(n, "little")  # letter at run end, else 0

    # t_m has 1s where m continuations end.  Runs of length >= 10 are
    # exactly the run ends preceded by 9 continuations; count them to
    # pick between the digit-sum path and the segmented-count path.
    t2 = cont & (cont << 8)
    t4 = t2 & (t2 << 16)
    t8 = t4 & (t4 << 32)
    flagmask = ((t8 & (cont << 64)) << 8) & runend01
    flags = flagmask.bit_count()

    if flags <= 10000:
        # S[j] = min(consecutive continuations ending at j, 8), so the
        # digit at a run end is '1' + S[end - 1] (capped at '9', with
        # flagged runs patched afterwards).
        t3 = t2 & (cont << 16)
        t5 = t4 & (cont << 32)
        ssum = cont + t2 + t3 + t4 + t5
        if t5:
            t6 = t5 & (cont << 40)
            ssum += t6 + (t6 & (cont << 48)) + t8
        digit = (runend01 * 49 + ((ssum << 8) & runend_ff)).to_bytes(n, "little")
        buf = bytearray(2 * n)
        buf[0::2] = letters
        buf[1::2] = digit
        out = bytes(buf).translate(None, delete=b"\x00")
        if flags:
            out = _fixup(out, flagmask.to_bytes(n, "little"),
                         runend01.to_bytes(n, "little"))
        return out

    # Many long runs: segmented parallel count.  a[j] becomes
    # min(consecutive continuations ending at j, 128) by doubling:
    # a[j] == s iff at least s continuations end at j, and then the
    # count extends by a[j - s].
    a = cont
    s = 1
    while s < 128:
        eq01 = ((a + ones * (128 - s)) & highs) >> 7
        a = a + ((a << (8 * s)) & (eq01 * 255))
        s *= 2
    c = (a << 8) & runend_ff     # min(run length - 1, 128) at run ends
    digit = (int.from_bytes(c.to_bytes(n, "little").translate(_DIG_T),
                            "little") & runend_ff).to_bytes(n, "little")
    buf = bytearray(2 * n)
    buf[0::2] = letters
    buf[1::2] = digit
    out = bytes(buf).translate(None, delete=b"\x00")
    if 255 in digit:             # runs of length >= 128: patch singly
        fbytes = digit.translate(bytes(1 if i == 255 else 0 for i in range(256)))
        out = _fixup(out, fbytes, runend01.to_bytes(n, "little"))
    # Each remaining placeholder byte encodes its run length; expand
    # each distinct value with one C-speed replace.
    for v in set(out.translate(None, delete=_NOT_PH)):
        out = out.replace(bytes((v,)), str(v - 127).encode())
    return out


def main():
    name = os.listdir("/input")[0]
    with open("/input/" + name, "rb") as f:
        data = f.read().rstrip(b"\r\n")
    out = encode(data) + b"\n"
    os.makedirs("/output", exist_ok=True)
    with open("/output/" + name[:-3] + ".out", "wb") as f:
        f.write(out)


main()
