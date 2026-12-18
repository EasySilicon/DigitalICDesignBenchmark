"""Transaction-level host oracle for the DMA public contract."""

from dataclasses import dataclass
import unittest


BEAT_BYTES = 16
MAX_BURST_BYTES = 64
PAGE_BYTES = 4096


@dataclass(frozen=True)
class Command:
    queue: int
    tag: int
    src: int
    dst: int
    src_stride: int
    dst_stride: int
    rows: int
    row_bytes: int


@dataclass(frozen=True)
class Burst:
    address: int
    beats: int
    first_byte: int
    end_byte: int


@dataclass(frozen=True)
class Completion:
    queue: int
    tag: int
    status: int
    failed_row: int
    committed_bytes: int


@dataclass(frozen=True)
class Row:
    reads: tuple[Burst, ...]
    writes: tuple[Burst, ...]
    payload_by_address: dict[int, int]


def bursts(start: int, size: int) -> tuple[Burst, ...]:
    end = start + size
    slices = []
    address = start - start % BEAT_BYTES
    while address < end:
        next_page = (address // PAGE_BYTES + 1) * PAGE_BYTES
        aligned_end = (end + BEAT_BYTES - 1) // BEAT_BYTES * BEAT_BYTES
        limit = min(next_page, aligned_end, address + MAX_BURST_BYTES)
        slices.append(
            Burst(
                address,
                (limit - address) // BEAT_BYTES,
                max(start, address),
                min(end, limit),
            )
        )
        address = limit
    return tuple(slices)


def expected_rows(cmd: Command, memory: dict[int, int]) -> tuple[Row, ...]:
    rows = []
    for index in range(cmd.rows):
        src = cmd.src + index * cmd.src_stride
        dst = cmd.dst + index * cmd.dst_stride
        payload = {
            dst + offset: memory[src + offset] for offset in range(cmd.row_bytes)
        }
        rows.append(
            Row(
                bursts(src, cmd.row_bytes),
                bursts(dst, cmd.row_bytes),
                payload,
            )
        )
    return tuple(rows)


def expected_result(
    cmd: Command,
    memory: dict[int, int],
    read_errors: frozenset[int] = frozenset(),
    write_errors: frozenset[int] = frozenset(),
) -> tuple[Completion, dict[int, int]]:
    """Error addresses are aligned burst bases within this command."""
    committed = {}
    for index, row in enumerate(expected_rows(cmd, memory)):
        if any(burst.address in read_errors for burst in row.reads):
            return Completion(cmd.queue, cmd.tag, 1, index, len(committed)), committed
        for burst in row.writes:
            if burst.address in write_errors:
                return Completion(cmd.queue, cmd.tag, 2, index, len(committed)), committed
            for address in range(burst.first_byte, burst.end_byte):
                committed[address] = row.payload_by_address[address]
    return Completion(cmd.queue, cmd.tag, 0, 0, len(committed)), committed


class OracleTests(unittest.TestCase):
    def setUp(self):
        self.cmd = Command(1, 7, 0x0FFD, 0x1FFC, 80, 96, 2, 70)
        self.memory = {
            self.cmd.src + row * self.cmd.src_stride + offset: (41 * row + offset) % 256
            for row in range(self.cmd.rows)
            for offset in range(self.cmd.row_bytes)
        }

    def test_page_split_and_tail(self):
        first_row = expected_rows(self.cmd, self.memory)[0]
        self.assertEqual(
            [(b.address, b.beats) for b in first_row.reads],
            [(0xFF0, 1), (0x1000, 4), (0x1040, 1)],
        )
        result, writes = expected_result(self.cmd, self.memory)
        self.assertEqual(result, Completion(1, 7, 0, 0, 140))
        self.assertNotIn(0x1FFB, writes)
        self.assertEqual(writes[0x1FFC], 0)
        self.assertEqual(writes[0x2000], 4)
        self.assertNotIn(self.cmd.dst + 70, writes)
        self.assertEqual(writes[self.cmd.dst + self.cmd.dst_stride], 41)

    def test_write_error_retains_only_committed_prefix(self):
        result, writes = expected_result(
            self.cmd, self.memory, write_errors=frozenset({0x2000})
        )
        self.assertEqual(result, Completion(1, 7, 2, 0, 4))
        self.assertEqual(writes, {0x1FFC + i: i for i in range(4)})
        self.assertNotIn(self.cmd.dst + self.cmd.dst_stride, writes)

    def test_read_error_does_not_write_failing_row(self):
        second_row = expected_rows(self.cmd, self.memory)[1]
        result, writes = expected_result(
            self.cmd,
            self.memory,
            read_errors=frozenset({second_row.reads[-1].address}),
        )
        self.assertEqual(result, Completion(1, 7, 1, 1, 70))
        self.assertEqual(sorted(writes), list(range(self.cmd.dst, self.cmd.dst + 70)))


if __name__ == "__main__":
    unittest.main()
