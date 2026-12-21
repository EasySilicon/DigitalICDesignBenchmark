#include "Vdma_2d.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

struct Burst {
    uint32_t address, beats, first = 0, end = 0;
    bool error;
};
struct Row {
    std::vector<Burst> reads, writes;
    size_t read_requests = 0, read_returns = 0, write_requests = 0, write_returns = 0;
    bool read_failed = false, write_failed = false;
};
struct Job {
    unsigned queue, tag, row_count, bytes;
    int src_stride, dst_stride;
    uint32_t src, dst;
    unsigned expected_status, expected_row, expected_bytes;
    bool accepted = false, completed = false;
    unsigned committed_bytes = 0;
    std::vector<Row> rows;
};
struct Case {
    std::string name;
    unsigned seed;
    int hold_queue, same_queue;
    bool hold_write, check_concurrency;
    std::vector<Job> jobs;
};
struct Pending {
    size_t job, row, burst;
    unsigned beat = 0;
    unsigned available;
};
using Outstanding = std::array<std::optional<Pending>, 4>;

bool load_case(std::istream& stream, Case& item) {
    unsigned jobs;
    if (!(stream >> item.name >> item.seed >> item.hold_queue >> item.hold_write >> item.same_queue
          >> item.check_concurrency >> jobs))
        return false;
    item.jobs.resize(jobs);
    for (Job& job : item.jobs) {
        stream >> job.queue >> job.tag >> job.src >> job.dst >> job.src_stride >> job.dst_stride
               >> job.row_count >> job.bytes >> job.expected_status >> job.expected_row
               >> job.expected_bytes;
        job.rows.resize(job.row_count);
        for (Row& row : job.rows) {
            unsigned reads, writes;
            stream >> reads >> writes;
            row.reads.resize(reads);
            row.writes.resize(writes);
            for (Burst& burst : row.reads)
                stream >> burst.address >> burst.beats >> burst.error;
            for (Burst& burst : row.writes)
                stream >> burst.address >> burst.beats >> burst.first >> burst.end >> burst.error;
        }
    }
    if (!stream) throw std::runtime_error("invalid trusted test vector");
    return true;
}

uint8_t data_byte(uint32_t address, unsigned seed) {
    return uint8_t(address ^ (address >> 9) ^ (address >> 17) ^ (seed * 13));
}

using Payload = std::vector<uint32_t>;

class Monitor {
public:
    void check(bool valid, bool ready, Payload value) {
        if (previous && (!valid || value != previous.value()))
            throw std::runtime_error("stalled output changed");
        previous = valid && !ready ? std::make_optional(std::move(value)) : std::nullopt;
    }
private:
    std::optional<Payload> previous;
};

enum class ByteTransform { Copy, Reverse, SwapWord, XorTag, Rotate };

class Simulation {
public:
    explicit Simulation(Case& item, ByteTransform transform) :
        test(item), rng(item.seed), transform(transform) {}

    void run() {
        reset();
        if (test.name == "aligned_128") check_midflight_reset();
        for (cycle = 0; cycle < 8000; ++cycle) {
            drive();
            dut.eval();
            check_contract();
            capture();
            if (test.check_concurrency && first_read_cycle && cycle - *first_read_cycle >= 24)
                require(concurrent_reads, "fewer than four distinct read IDs within 24 cycles");
            tick();
            if (completed == test.jobs.size()) {
                if (empty_cycle++ == 5) break;
            }
        }
        require(completed == test.jobs.size(), "timeout / incomplete descriptors");
        if (test.hold_queue >= 0)
            require(isolation_released, "other queue did not finish while a response was withheld");
        if (test.same_queue >= 0)
            require(same_queue_parallel, "two same-queue descriptors never shared read flight");
        if (test.check_concurrency)
            require(concurrent_reads, "fewer than four distinct read IDs within 24 cycles");
        std::cout << test.name << " PASS jobs=" << completed << " cycles=" << cycle;
        if (test.check_concurrency) std::cout << " read_window=" << read_concurrency_cycles;
        std::cout << "\n";
    }

private:
    Case& test;
    std::mt19937 rng;
    Vdma_2d dut;
    const ByteTransform transform;
    unsigned cycle = 0, completed = 0, empty_cycle = 0;
    unsigned command_index = 0;
    bool command_driven = false;
    Outstanding reads, writes;
    std::optional<unsigned> read_response, write_response;
    std::optional<unsigned> first_read_cycle;
    unsigned read_ids_seen = 0, read_concurrency_cycles = 0;
    bool isolation_released = false, isolation_pending_seen = false;
    bool same_queue_parallel = false, concurrent_reads = false;
    bool read_stalled = false, read_previously_stalled = false;
    Monitor rd_monitor, wr_monitor, done_monitor;
    std::string operation;

    void require(bool ok, const char* message) const {
        if (!ok) throw std::runtime_error(
            test.name + " cycle " + std::to_string(cycle) + " " + operation + ": " + message);
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void reset() {
        dut.clk = 0;
        dut.rst_n = 0;
        dut.cmd_valid = 0;
        dut.rd_ready = 0;
        dut.rr_valid = 0;
        dut.wr_ready = 0;
        dut.wb_valid = 0;
        dut.done_ready = 0;
        dut.eval();
        tick();
        require(!dut.cmd_ready && !dut.rd_valid && !dut.rr_ready && !dut.wr_valid &&
                !dut.wb_ready && !dut.done_valid, "active handshake during reset");
        dut.rst_n = 1;
    }

    void check_midflight_reset() {
        operation = "midflight reset";
        const Job& job = test.jobs.front();
        dut.cmd_valid = 1;
        dut.cmd_queue = job.queue;
        dut.cmd_tag = job.tag;
        dut.cmd_src = job.src;
        dut.cmd_dst = job.dst;
        dut.cmd_src_stride = unsigned(job.src_stride) & 0x1ffu;
        dut.cmd_dst_stride = unsigned(job.dst_stride) & 0x1ffu;
        dut.cmd_rows = job.row_count;
        dut.cmd_row_bytes = job.bytes;
        for (unsigned ticks = 0; ticks < 8000 && dut.cmd_valid; ++ticks) {
            dut.eval();
            const bool accepted = dut.cmd_ready;
            tick();
            if (accepted) dut.cmd_valid = 0;
        }
        require(!dut.cmd_valid, "could not stage reset stimulus");
        dut.rd_ready = 1;
        bool issued = false;
        for (unsigned ticks = 0; ticks < 8000 && !issued; ++ticks) {
            dut.eval();
            issued = dut.rd_valid;
            tick();
        }
        require(issued, "could not create an outstanding read before reset");
        reset();
        dut.rd_ready = 1;
        dut.wr_ready = 1;
        dut.done_ready = 1;
        for (unsigned ticks = 0; ticks < 12; ++ticks) {
            dut.eval();
            require(!dut.rd_valid && !dut.wr_valid && !dut.done_valid,
                    "stale request or completion escaped reset");
            tick();
        }
    }

    bool hold(const Pending& pending, bool is_read) {
        const Job& job = test.jobs[pending.job];
        if (test.hold_queue >= 0 && int(job.queue) == test.hold_queue && !isolation_released && is_read != test.hold_write) {
            isolation_pending_seen = true;
            return true;
        }
        if (is_read && int(job.queue) == test.same_queue && !same_queue_parallel)
            return true;
        if (is_read && test.check_concurrency && !concurrent_reads)
            return true;
        return false;
    }

    void choose_response(
        std::optional<unsigned>& selection, const Outstanding& requests, bool is_read
    ) {
        if (selection) return;
        const unsigned begin = rng() % 4;
        for (unsigned offset = 0; offset < 4; ++offset) {
            const unsigned id = (begin + offset) % 4;
            if (requests[id] && cycle >= requests[id]->available && !hold(*requests[id], is_read)) {
                selection = id;
                return;
            }
        }
    }

    void drive() {
        if (!command_driven && command_index < test.jobs.size()) {
            const Job& next = test.jobs[command_index];
            const bool isolation_ready = test.hold_queue < 0
                || int(next.queue) == test.hold_queue || isolation_pending_seen;
            command_driven = isolation_ready && (test.check_concurrency || rng() % 4 != 0);
        }
        dut.cmd_valid = command_driven;
        if (command_driven) {
            const Job& job = test.jobs[command_index];
            dut.cmd_queue = job.queue;
            dut.cmd_tag = job.tag;
            dut.cmd_src = job.src;
            dut.cmd_dst = job.dst;
            dut.cmd_src_stride = unsigned(job.src_stride) & 0x1ffu;
            dut.cmd_dst_stride = unsigned(job.dst_stride) & 0x1ffu;
            dut.cmd_rows = job.row_count;
            dut.cmd_row_bytes = job.bytes;
        }
        const bool draining = completed == test.jobs.size();
        dut.rd_ready = (draining || test.check_concurrency || rng() % 4 != 0);
        dut.wr_ready = (draining || rng() % 4 != 0);
        const bool completion_ready = draining || rng() % 3 != 0;
        dut.done_ready = test.hold_queue >= 0 || completion_ready;

        choose_response(read_response, reads, true);
        choose_response(write_response, writes, false);
        dut.rr_valid = read_response.has_value();
        if (read_response) {
            const Pending& pending = reads[read_response.value()].value();
            const Burst& burst = test.jobs[pending.job].rows[pending.row].reads[pending.burst];
            dut.rr_id = read_response.value();
            dut.rr_last = pending.beat + 1 == burst.beats;
            dut.rr_error = burst.error && pending.beat == 0;
            for (unsigned word = 0; word < 4; ++word) {
                dut.rr_data[word] = 0;
                for (unsigned byte = 0; byte < 4; ++byte) {
                    unsigned address = burst.address + 16 * pending.beat + 4 * word + byte;
                    dut.rr_data[word] |= uint32_t(data_byte(address, test.seed)) << (byte * 8);
                }
            }
        }
        dut.wb_valid = write_response.has_value();
        if (write_response) {
            const Pending& pending = writes[write_response.value()].value();
            dut.wb_id = write_response.value();
            dut.wb_error = test.jobs[pending.job].rows[pending.row].writes[pending.burst].error;
        }
    }

    void check_contract() {
        operation = "read rule";
        rd_monitor.check(dut.rd_valid, dut.rd_ready, {dut.rd_id, dut.rd_addr, dut.rd_len_m1});
        read_previously_stalled = read_stalled;
        read_stalled = dut.rd_valid && !dut.rd_ready;
        if (dut.rd_valid && !read_previously_stalled) {
            const auto next = match(true, dut.rd_addr);
            if (next)
                require(!test.jobs[next->job].rows[next->row].read_failed,
                        "new read after observed error");
        }
        operation = "write rule";
        Payload wr_payload{dut.wr_id, dut.wr_addr, dut.wr_len_m1, uint32_t(dut.wr_strb),
                           uint32_t(dut.wr_strb >> 32)};
        for (unsigned word = 0; word < 16; ++word) wr_payload.push_back(dut.wr_data[word]);
        wr_monitor.check(dut.wr_valid, dut.wr_ready, std::move(wr_payload));
        operation = "completion rule";
        done_monitor.check(dut.done_valid, dut.done_ready,
            {dut.done_queue, dut.done_tag, dut.done_status, dut.done_fail_row, dut.done_bytes});
    }

    std::optional<Pending> match(bool is_read, uint32_t address) {
        for (size_t j = 0; j < test.jobs.size(); ++j) {
            Job& job = test.jobs[j];
            if (!job.accepted || job.completed) continue;
            for (size_t r = 0; r < job.rows.size(); ++r) {
                Row& row = job.rows[r];
                if (row.write_failed) break;
                if (row.write_returns == row.writes.size() && !row.writes.empty()) continue;
                const auto& plan = is_read ? row.reads : row.writes;
                const size_t next = is_read ? row.read_requests : row.write_requests;
                if (next < plan.size() && plan[next].address == address)
                    return Pending{j, r, next, 0, 0};
                break;
            }
        }
        return std::nullopt;
    }

    void accept_read() {
        operation = "read request";
        require(!reads[dut.rd_id], "read ID reused before final response");
        const auto found = match(true, dut.rd_addr);
        require(found.has_value(), "unexpected read address, order, or next row");
        Pending pending = found.value();
        pending.available = cycle + 2 + unsigned(rng() % 12);
        Row& row = test.jobs[pending.job].rows[pending.row];
        require(!row.read_failed || read_previously_stalled, "new read after observed error");
        require(unsigned(dut.rd_len_m1) + 1 == row.reads[pending.burst].beats,
                "incorrect read burst length");
        ++row.read_requests;
        if (!first_read_cycle) first_read_cycle = cycle;
        if (cycle - *first_read_cycle <= 24) {
            read_ids_seen |= 1u << dut.rd_id;
            if (!concurrent_reads && read_ids_seen == 0xF) {
                concurrent_reads = true;
                read_concurrency_cycles = cycle - *first_read_cycle;
            }
        }
        for (const auto& other : reads) {
            if (other && other->job != pending.job && int(test.jobs[pending.job].queue) == test.same_queue
                && int(test.jobs[other->job].queue) == test.same_queue)
                same_queue_parallel = true;
        }
        reads[dut.rd_id] = pending;
    }

    void accept_write() {
        operation = "write request";
        require(!writes[dut.wr_id], "write ID reused before response");
        const auto found = match(false, dut.wr_addr);
        require(found.has_value(), "unexpected write address, order, or side effect after error");
        Pending pending = found.value();
        pending.available = cycle + 2 + unsigned(rng() % 12);
        Job& job = test.jobs[pending.job];
        Row& row = job.rows[pending.row];
        const Burst& burst = row.writes[pending.burst];
        require(row.read_returns == row.reads.size() && !row.read_failed, "write before successful row read");
        require(row.write_returns == row.write_requests, "write before previous write response");
        require(unsigned(dut.wr_len_m1) + 1 == burst.beats, "incorrect write burst length");
        for (unsigned lane = 0; lane < burst.beats * 16; ++lane) {
            const uint32_t address = burst.address + lane;
            const bool enabled = address >= burst.first && address < burst.end;
            require(bool((dut.wr_strb >> lane) & 1) == enabled, "bad byte strobe");
            if (enabled) {
                const uint32_t row_src = uint32_t(int64_t(job.src) + int64_t(pending.row) * job.src_stride);
                const uint32_t row_dst = uint32_t(int64_t(job.dst) + int64_t(pending.row) * job.dst_stride);
                const unsigned offset = address - row_dst;
                unsigned src_offset = offset;
                if (transform == ByteTransform::Reverse) {
                    src_offset = job.bytes - 1 - offset;
                } else if (transform == ByteTransform::SwapWord) {
                    const unsigned group_start = offset & ~3u;
                    const unsigned group_size = std::min(4u, job.bytes - group_start);
                    src_offset = group_start + group_size - 1 - (offset - group_start);
                } else if (transform == ByteTransform::Rotate) {
                    src_offset = (offset + 1) % job.bytes;
                }
                uint8_t expected = data_byte(row_src + src_offset, test.seed);
                if (transform == ByteTransform::XorTag)
                    expected ^= uint8_t(job.tag + pending.row);
                const uint8_t actual = uint8_t(dut.wr_data[lane / 4] >> (8 * (lane % 4)));
                require(actual == expected, "incorrect destination byte");
            }
        }
        ++row.write_requests;
        writes[dut.wr_id] = pending;
    }

    void accept_completion() {
        operation = "completion";
        Job* head = nullptr;
        for (Job& job : test.jobs)
            if (job.accepted && !job.completed && job.queue == dut.done_queue) {
                head = &job;
                break;
            }
        require(head && head->tag == dut.done_tag, "per-queue completion order or tag is wrong");
        Job& job = *head;
        for (const Row& row : job.rows) {
            require(row.write_returns == row.writes.size() && row.write_returns == row.write_requests,
                    "completion missing an expected write or response");
            require(row.read_returns == row.read_requests, "completion before read responses drained");
            if (!row.read_failed)
                require(row.read_returns == row.reads.size(), "completion missing a required read");
        }
        if (job.expected_status == 1)
            require(job.rows[job.expected_row].read_failed, "reported read error before receiving one");
        require(dut.done_status == job.expected_status && dut.done_fail_row == job.expected_row
                && dut.done_bytes == job.expected_bytes && job.committed_bytes == job.expected_bytes,
                "incorrect completion status, row or byte count");
        job.completed = true;
        ++completed;
        if (test.hold_queue >= 0 && int(job.queue) != test.hold_queue)
            isolation_released = isolation_pending_seen && std::all_of(
                test.jobs.begin(), test.jobs.end(), [this](const Job& each) {
                    return int(each.queue) == test.hold_queue || each.completed;
                });
    }

    void receive_read() {
        Pending& pending = reads[read_response.value()].value();
        Row& row = test.jobs[pending.job].rows[pending.row];
        ++pending.beat;
        row.read_failed |= dut.rr_error;
        if (dut.rr_last) {
            ++row.read_returns;
            reads[read_response.value()].reset();
        } else {
            pending.available = cycle + 1 + rng() % 4;
        }
        read_response.reset();
    }

    void receive_write() {
        const Pending pending = writes[write_response.value()].value();
        Job& job = test.jobs[pending.job];
        Row& row = job.rows[pending.row];
        const Burst& burst = row.writes[pending.burst];
        ++row.write_returns;
        row.write_failed |= burst.error;
        if (!burst.error) job.committed_bytes += burst.end - burst.first;
        writes[write_response.value()].reset();
        write_response.reset();
    }

    void capture() {
        if (dut.cmd_valid && dut.cmd_ready) {
            test.jobs[command_index++].accepted = true;
            command_driven = false;
        }
        if (dut.rd_valid && dut.rd_ready) accept_read();
        if (dut.wr_valid && dut.wr_ready) accept_write();
        if (dut.done_valid && dut.done_ready) accept_completion();
        if (dut.rr_valid && dut.rr_ready) receive_read();
        if (dut.wb_valid && dut.wb_ready) receive_write();
    }
};

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    ByteTransform transform = ByteTransform::Copy;
    bool all_cases = false;
    for (int i = 2; i < argc; ++i) {
        const std::string flag(argv[i]);
        if (flag == "--reverse-bytes") transform = ByteTransform::Reverse;
        else if (flag == "--swap-word-bytes") transform = ByteTransform::SwapWord;
        else if (flag == "--xor-tag") transform = ByteTransform::XorTag;
        else if (flag == "--rotate-rows") transform = ByteTransform::Rotate;
        else if (flag == "--all-cases") all_cases = true;
        else return 2;
    }
    try {
        std::ifstream vectors(argv[1]);
        Case test{};
        unsigned total = 0;
        unsigned passed = 0;
        while (load_case(vectors, test)) {
            try {
                Simulation(test, transform).run();
                ++passed;
            } catch (const std::exception& error) {
                if (!all_cases) throw;
                std::cout << "FAILED_DMA " << test.name << ' ' << error.what() << '\n';
            }
            test = {};
            ++total;
        }
        if (!total) throw std::runtime_error("no test vectors");
        if (all_cases) std::cout << "RESULT_DMA " << passed << ' ' << total << '\n';
        else std::cout << "PASS_DMA " << total << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
