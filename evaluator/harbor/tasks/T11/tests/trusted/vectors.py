"""Private stimulus generator. The simulator gets no implementation details."""

import random
from dataclasses import dataclass, replace

from oracle import Command, expected_result, expected_rows


@dataclass(frozen=True)
class Case:
    name: str
    commands: tuple[Command, ...]
    read_failures: dict[int, tuple[int, int]]
    write_failures: dict[int, tuple[int, int]]
    hold_queue: int = -1
    hold_write: bool = False
    check_same_queue: int = -1
    check_global_concurrency: bool = False


def data_byte(address, seed):
    return (address ^ (address >> 9) ^ (address >> 17) ^ (seed * 13)) & 255


def command(queue, tag, src_offset, dst_offset, rows, width, src_stride=None, dst_stride=None):
    return Command(
        queue, tag, 0x10000 + 0x4000 * tag + src_offset,
        0x80000000 + 0x4000 * tag + dst_offset,
        src_stride or width + 7, dst_stride or width + 11, rows, width,
    )


def cases(seed):
    rng = random.Random(seed)

    yield Case("aligned_128", (command(0, 1, 0, 0, 1, 128),), {}, {})
    large_stride = replace(
        command(1, 2, 4093, 4092, 3, 70, 255, 255),
        src=0xF6A0FFFD, dst=0x01791FFC,
    )
    yield Case("page_split", (large_stride,), {}, {})
    yield Case("read_error", (command(0, 3, 4095, 4095, 3, 95),), {3: (1, -1)}, {})
    yield Case("early_read_error", (command(0, 26, 4095, 9, 3, 95),), {26: (0, 0)}, {})
    yield Case("write_error", (command(1, 4, 4091, 4092, 3, 95),), {}, {4: (0, 1)})
    yield Case(
        "same_queue_concurrency",
        (command(0, 5, 1, 2, 1, 16), command(0, 6, 5, 7, 1, 16)),
        {}, {}, check_same_queue=0,
    )
    for held_queue in (0, 1):
        yield Case(
            f"isolation_{held_queue}",
            tuple(command(q, tag, 0, 0, 1, 16) for tag, q in
                  enumerate((held_queue, held_queue, 1 - held_queue, 1 - held_queue), 7)),
            {}, {}, hold_queue=held_queue,
        )
    for held_queue in (0, 1):
        other = 1 - held_queue
        jobs = (
            command(held_queue, 30, 4091, 4092, 3, 95),
            command(held_queue, 31, 11, 4090, 2, 64),
            command(other, 32, 4093, 7, 2, 70),
            command(other, 33, 12, 13, 3, 55),
        )
        yield Case(
            f"write_isolation_{held_queue}", jobs,
            {}, {32: (0, 1)}, hold_queue=held_queue, hold_write=True,
        )
    yield Case(
        "same_queue_commit_order",
        (command(1, 11, 4094, 4090, 6, 125), command(1, 12, 0, 0, 1, 1),
         command(0, 13, 13, 4, 1, 17)),
        {}, {}, check_same_queue=1,
    )
    concurrency = tuple(
        replace(command(queue, address_id, 0, 0, 1, 16), tag=tag)
        for queue, address_id, tag in ((0, 16, 28), (1, 17, 28), (0, 18, 29), (1, 19, 29))
    )
    yield Case(
        "public_concurrency_window", concurrency,
        {}, {}, check_global_concurrency=True,
    )
    for number in range(14):
        cmds = tuple(
            command(
                rng.randrange(2), tag, rng.choice((0, 4070, 4080, 4095)) + rng.randrange(16),
                rng.choice((0, 4064, 4080, 4095)) + rng.randrange(16),
                rng.randint(1, 8), rng.choice((1, 15, 16, 17, 63, 64, 65, 127, 128)),
            )
            for tag in range(16, 25)
        )
        reads = {cmds[0].tag: (cmds[0].rows - 1, -1)} if number % 3 == 0 else {}
        writes = {cmds[3].tag: (0, 0)} if number % 3 == 1 else {}
        yield Case(f"mixed_{number:02}", cmds, reads, writes)


def print_case(case, seed, output):
    print(case.name, seed, case.hold_queue, int(case.hold_write), case.check_same_queue,
          int(case.check_global_concurrency), len(case.commands), file=output)
    for cmd in case.commands:
        memory = {
            cmd.src + row * cmd.src_stride + lane:
            data_byte(cmd.src + row * cmd.src_stride + lane, seed)
            for row in range(cmd.rows) for lane in range(cmd.row_bytes)
        }
        rows = expected_rows(cmd, memory)
        failures = []
        for choices, field in ((case.read_failures, "reads"), (case.write_failures, "writes")):
            if cmd.tag in choices:
                row_index, burst_index = choices[cmd.tag]
                failures.append({getattr(rows[row_index], field)[burst_index].address})
            else:
                failures.append(set())
        result, _ = expected_result(cmd, memory, *failures)
        print(cmd.queue, cmd.tag, cmd.src, cmd.dst, cmd.src_stride, cmd.dst_stride,
              cmd.rows, cmd.row_bytes, result.status, result.failed_row,
              result.committed_bytes, file=output)
        for index, row in enumerate(rows):
            reads = row.reads
            writes = row.writes
            if result.status:
                if index > result.failed_row:
                    reads, writes = (), ()
                elif index == result.failed_row:
                    if result.status == 1:
                        writes = ()
                    else:
                        last = next(i for i, burst in enumerate(writes) if burst.address in failures[1])
                        writes = writes[:last + 1]
            print(len(reads), len(writes), file=output)
            for burst in reads:
                print(burst.address, burst.beats, int(burst.address in failures[0]), file=output)
            for burst in writes:
                print(burst.address, burst.beats, burst.first_byte, burst.end_byte,
                      int(burst.address in failures[1]), file=output)


def generate(seed, output, selected=None):
    for case in cases(seed):
        if selected is None or case.name == selected:
            print_case(case, seed, output)
