#!/usr/bin/env python3
"""Minimal zero-dependency Byte-mode QR Code SVG generator (Versions 1-6, ECC-L).

Supports payloads up to 134 UTF-8 bytes (receiver URLs, Wi-Fi credentials, Bluetooth info).
"""

import html

# (version, size, total_data_cw, ec_cw_per_block, num_blocks, align_centers)
QR_SPECS = [
    (1, 21, 19, 7, 1, ()),
    (2, 25, 34, 10, 1, (6, 18)),
    (3, 29, 55, 15, 1, (6, 22)),
    (4, 33, 80, 20, 1, (6, 26)),
    (5, 37, 108, 26, 1, (6, 30)),
    (6, 41, 136, 18, 2, (6, 34)),
]


def _gf_init():
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_GF_EXP, _GF_LOG = _gf_init()


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree):
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, factor)
        poly = nxt
    return poly


def _rs_remainder(data, ec_len):
    gen = _rs_gen_poly(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data) :]


def _encode_codewords(payload_bytes):
    n = len(payload_bytes)
    spec = None
    for s in QR_SPECS:
        # 4 bits mode + 8 bits len + 8*n bits data <= total_data_cw * 8
        if 12 + n * 8 <= s[2] * 8:
            spec = s
            break
    if spec is None:
        raise ValueError("QR payload too long (max 134 UTF-8 bytes)")

    ver, size, total_data, ec_len, blocks, align = spec
    bits = [0, 1, 0, 0]  # Byte mode (0100)
    for shift in range(7, -1, -1):
        bits.append((n >> shift) & 1)
    for b in payload_bytes:
        for shift in range(7, -1, -1):
            bits.append((b >> shift) & 1)

    max_bits = total_data * 8
    term = min(4, max_bits - len(bits))
    bits.extend([0] * term)
    while len(bits) % 8 != 0:
        bits.append(0)

    data_cw = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        data_cw.append(val)

    pad_bytes = (0xEC, 0x11)
    idx = 0
    while len(data_cw) < total_data:
        data_cw.append(pad_bytes[idx & 1])
        idx += 1

    blk_size = total_data // blocks
    data_blocks = []
    ec_blocks = []
    for b_idx in range(blocks):
        chunk = data_cw[b_idx * blk_size : (b_idx + 1) * blk_size]
        data_blocks.append(chunk)
        ec_blocks.append(_rs_remainder(chunk, ec_len))

    interleaved = []
    for i in range(blk_size):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(ec_len):
        for blk in ec_blocks:
            interleaved.append(blk[i])

    return ver, size, align, interleaved


def _place_finder(grid, func, row, col):
    size = len(grid)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = row + dr, col + dc
            if not (0 <= r < size and 0 <= c < size):
                continue
            if 0 <= dr <= 6 and 0 <= dc <= 6:
                val = (
                    1
                    if (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4))
                    else 0
                )
            else:
                val = 0
            grid[r][c] = val
            func[r][c] = True


def _place_align(grid, func, center_r, center_c):
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            r, c = center_r + dr, center_c + dc
            val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
            grid[r][c] = val
            func[r][c] = True


def _format_bits(mask_id):
    # ECC-L = 01 (2 bits) + mask_id (3 bits) -> 5-bit data
    data = (0b01 << 3) | mask_id
    rem = data << 10
    poly = 0b10100110111
    for i in range(14, 9, -1):
        if (rem >> i) & 1:
            rem ^= poly << (i - 10)
    return ((data << 10) | rem) ^ 0b101010000010010


def _build_matrix(text):
    raw = text.encode("utf-8")
    _ver, size, align, codewords = _encode_codewords(raw)

    grid = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    _place_finder(grid, func, 0, 0)
    _place_finder(grid, func, 0, size - 7)
    _place_finder(grid, func, size - 7, 0)

    for r in align:
        for c in align:
            if (r == 6 and c == 6) or (r == 6 and c == size - 7) or (r == size - 7 and c == 6):
                continue
            _place_align(grid, func, r, c)

    # Timing patterns & dark module
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        grid[6][i] = val
        func[6][i] = True
        grid[i][6] = val
        func[i][6] = True
    grid[size - 8][8] = 1
    func[size - 8][8] = True

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        if i < 7:
            func[size - 1 - i][8] = True

    # Place codeword bits in zigzag
    bit_stream = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bit_stream.append((cw >> shift) & 1)

    b_idx = 0
    up = True
    col = size - 1
    while col >= 1:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not func[r][c]:
                    grid[r][c] = bit_stream[b_idx] if b_idx < len(bit_stream) else 0
                    b_idx += 1
        up = not up
        col -= 2

    # Mask 0 ((r + c) % 2 == 0) is simple and clean; pick best mask of 0..3
    best_grid = None
    best_penalty = 10**9
    for mask_id in range(4):
        cand = [row[:] for row in grid]
        for r in range(size):
            for c in range(size):
                if not func[r][c]:
                    invert = (
                        ((r + c) % 2 == 0)
                        if mask_id == 0
                        else (r % 2 == 0)
                        if mask_id == 1
                        else (c % 3 == 0)
                        if mask_id == 2
                        else ((r + c) % 3 == 0)
                    )
                    if invert:
                        cand[r][c] ^= 1
        # Write format bits
        fmt = _format_bits(mask_id)
        for i in range(15):
            bit = (fmt >> i) & 1
            if i < 6:
                cand[i][8] = bit
            elif i < 8:
                cand[i + 1][8] = bit
            else:
                cand[size - 15 + i][8] = bit
            if i < 8:
                cand[8][size - 1 - i] = bit
            elif i < 9:
                cand[8][15 - i] = bit
            else:
                cand[8][14 - i] = bit

        # Penalty heuristic (runs of 5+ + balance)
        pen = abs(sum(sum(row) for row in cand) * 2 - size * size)
        for r in range(size):
            run = 1
            for c in range(1, size):
                if cand[r][c] == cand[r][c - 1]:
                    run += 1
                    if run == 5:
                        pen += 3
                    elif run > 5:
                        pen += 1
                else:
                    run = 1
        if pen < best_penalty:
            best_penalty = pen
            best_grid = cand

    return best_grid


def render_qr_svg(text, box_size=8, border=3, fg="#0b0f17", bg="#ffffff"):
    """Return a clean standalone SVG string encoding `text`."""
    matrix = _build_matrix(text)
    size = len(matrix)
    dim = (size + border * 2) * box_size
    rects = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                x = (c + border) * box_size
                y = (r + border) * box_size
                rects.append(f'<rect x="{x}" y="{y}" width="{box_size}" height="{box_size}"/>')
    title_esc = html.escape(text, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" role="img" aria-label="{title_esc}">'
        f'<rect width="100%" height="100%" fill="{bg}"/>'
        f'<g fill="{fg}">{"".join(rects)}</g>'
        f"</svg>"
    )
