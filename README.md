[![make.fun](https://make.fun/badge/u-hazel-marten-61-8892-fastest-run-length-encoder-8d64be58.svg)](https://make.fun/c/u-hazel-marten-61-8892-fastest-run-length-encoder-8d64be58)
[![rank](https://make.fun/badge/u-hazel-marten-61-8892-fastest-run-length-encoder-8d64be58/ruofanliu2027-cyber/makefun-rle-fast/rank.svg)](https://make.fun/c/u-hazel-marten-61-8892-fastest-run-length-encoder-8d64be58)
[![reward](https://make.fun/badge/u-hazel-marten-61-8892-fastest-run-length-encoder-8d64be58/ruofanliu2027-cyber/makefun-rle-fast/reward.svg)](https://make.fun/c/u-hazel-marten-61-8892-fastest-run-length-encoder-8d64be58)

# Fastest Run-Length Encoder

Entry for the make.fun "Fastest Run-Length Encoder" bounty. `main.py`
(Python 3.13, standard library only) reads the single file in `/input`,
run-length encodes its line of lowercase letters (`aaabbc` -> `a3b2c1`),
and writes the encoding to the matching file in `/output`.

## Approach

The input bytes are treated as one big integer, so byte-parallel masks
are computed with a handful of C-speed bigint operations: XOR with a
shifted copy marks where runs continue, and adding `0x7f` per byte
sets a high bit exactly at run ends (adjacent-letter XORs are below 32,
so no carries cross byte boundaries). From those masks the program
picks a strategy by the input's shape:

- Almost all runs of length 1: interleave `1`s via strided slice
  assignment and patch the few long runs.
- Few runs overall: walk run ends with `bytes.find`.
- Few runs of length >= 10: sum shifted continuation masks to get each
  run's digit in parallel, interleave letters/digits, delete the zero
  slots of continuation positions with `bytes.translate`, then patch
  the long runs.
- Many long runs: a segmented parallel count (doubling) yields every
  run length capped at 128; lengths 10..127 are encoded as placeholder
  bytes and expanded with one `bytes.replace` per distinct length.

Locally (900,000 letters, encode only) this runs in roughly 3 ms on
alternating letters, 14 ms on random letters, and at most ~44 ms on
medium-length runs, versus ~80-150 ms for a plain Python loop.
