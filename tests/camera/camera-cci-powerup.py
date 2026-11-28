#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the Liuqin CCI reset and shared interrupt paths with mock MMIO."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--kernel', '--source', type=Path, required=True)
    kernel = args.parse_args().kernel
    source = (kernel / 'drivers/i2c/busses/i2c-qcom-cci.c').read_text()

    def function(name):
        start = source.index(name)
        return source[start:source.index('\n}\n', start) + 3]

    regs = '\n'.join(line for line in source.splitlines()
                     if line.startswith(('#define CCI_RESET_', '#define CCI_HALT_',
                                         '#define CCI_IRQ_')))
    harness = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
typedef uint32_t u32;
typedef uint8_t u8;
typedef uint16_t u16;
typedef int irqreturn_t;
#define IRQ_NONE 0
#define IRQ_HANDLED 1
#define BIT(n) (1U << (n))
#define CCI_TIMEOUT 100
#define unlikely(x) (x)
#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, y) ((x) = (y))
#define dev_err(...) ((void)0)
struct completion { unsigned int done; };
#define __maybe_unused
struct device { void *data; };
struct i2c_adapter { void *data; };
struct i2c_msg { unsigned int flags; u16 addr, len; u8 *buf; };
#define I2C_M_RD 1
struct cci_master {
    struct cci *cci;
    int master, status;
    struct completion irq_complete;
};
struct cci {
    unsigned char *base;
    struct cci_master master[2];
    struct completion reset_done;
    bool local_reset, prepare_front_master, front_ready;
    int transfer_lock;
    void *dev;
};
static unsigned int status, last_reset;
static int program_count;
static unsigned int expected_master;
static unsigned int writes, reads, pm_refs;
static int write_result, pm_result;
static void down_write(int *lock) { assert(!*lock); *lock = -1; }
static void up_write(int *lock) { assert(*lock == -1); *lock = 0; }
static void downgrade_write(int *lock) { assert(*lock == -1); *lock = 1; }
static void down_read(int *lock) { assert(*lock >= 0); (*lock)++; }
static void up_read(int *lock) { assert(*lock > 0); (*lock)--; }
static struct cci_master *i2c_get_adapdata(struct i2c_adapter *a) { return a->data; }
static int pm_runtime_get_sync(void *dev) { (void)dev; pm_refs++; return pm_result; }
static void pm_runtime_put_autosuspend(void *dev) { (void)dev; assert(pm_refs); pm_refs--; }
static int cci_i2c_read(struct cci *c, u16 m, u16 a, u8 *b, u16 len) {
    assert(c->transfer_lock == 1 && pm_refs);
    reads++;
    return 0;
}
static int cci_i2c_write(struct cci *c, u16 m, u16 a, u8 *b, u16 len) {
    assert(c->transfer_lock == 1 && pm_refs);
    writes++;
    return write_result;
}

static bool inject_ack;
static void complete(struct completion *c) { c->done++; }
static void reinit_completion(struct completion *c) { c->done = 0; }
static struct cci *dev_get_drvdata(struct device *dev) { return dev->data; }
static void cci_disable_clocks(struct cci *c) { assert(!pm_refs); }
static void cci_init_master(struct cci *cci, unsigned int m) {
    assert(cci->transfer_lock == -1 && m == expected_master);
    program_count++;
}
static unsigned char mmio[0x1000];
static struct cci c = { .base = mmio };
''' + regs + r'''
static u32 readl(unsigned char *addr) {
    assert(addr == mmio + CCI_IRQ_STATUS_0);
    return status;
}
static void writel(u32 value, unsigned char *addr) {
    if (addr == mmio + CCI_IRQ_CLEAR_0) { status &= ~value; return; }
    if (addr == mmio + CCI_IRQ_GLOBAL_CLEAR_CMD) return;
    assert(addr == mmio + CCI_RESET_CMD && c.transfer_lock == -1);
    last_reset = value;
}
''' + function('static irqreturn_t cci_isr(') + r'''
static int wait_for_completion_timeout(struct completion *comp, unsigned int ticks) {
    assert(comp == &c.reset_done && ticks == CCI_TIMEOUT && !comp->done);
    assert(c.local_reset && c.transfer_lock && last_reset == (expected_master ? CCI_RESET_CMD_M1_MASK : CCI_RESET_CMD_M0_MASK));
    if (inject_ack) {
        status = CCI_IRQ_STATUS_0_RST_DONE_ACK;
        assert(cci_isr(0, &c) == IRQ_HANDLED);
    }
    return comp->done;
}
''' + function('static int cci_reset_master(') + function('static int cci_xfer(') + function('static int __maybe_unused cci_suspend_runtime(') + r'''
int main(void) {
    c.master[1].master = 1;
    c.master[0].cci = &c;
    c.transfer_lock = -1;
    inject_ack = true;
    assert(cci_reset_master(&c, 0) == 0);
    assert(!c.local_reset && program_count == 1);
    assert(!c.master[0].irq_complete.done && !c.master[1].irq_complete.done);
    expected_master = 1;
    assert(cci_reset_master(&c, 1) == 0);
    assert(!c.local_reset && program_count == 2);
    assert(!c.master[0].irq_complete.done && !c.master[1].irq_complete.done);

    inject_ack = false;
    assert(cci_reset_master(&c, 1) == -ETIMEDOUT);
    assert(!c.local_reset && program_count == 2);

    /* A real peer REPORT sharing a reset IRQ still belongs to the peer. */
    c.local_reset = true;
    status = CCI_IRQ_STATUS_0_RST_DONE_ACK | CCI_IRQ_STATUS_0_I2C_M1_Q0_REPORT;
    assert(cci_isr(0, &c) == IRQ_HANDLED);
    assert(c.reset_done.done == 1 && !c.master[0].irq_complete.done);
    assert(c.master[1].irq_complete.done == 1);
    c.local_reset = false;
    status = CCI_IRQ_STATUS_0_RST_DONE_ACK;
    assert(cci_isr(0, &c) == IRQ_HANDLED);
    assert(c.master[0].irq_complete.done == 1 && c.master[1].irq_complete.done == 2);

    struct i2c_msg pair[] = { { .addr=0x51 }, { .addr=0x51, .flags=I2C_M_RD } };
    struct i2c_adapter front = { &c.master[0] }, rear = { &c.master[1] };
    c.master[1].cci = &c;
    c.prepare_front_master = true;
    struct device dev = { &c };
    assert(cci_suspend_runtime(&dev) == 0 && !c.front_ready);
    c.transfer_lock = 0;
    program_count = 0;
    inject_ack = true;
    assert(cci_xfer(&rear, pair, 2) == 2 && !program_count);
    expected_master = 0;
    assert(cci_xfer(&front, pair, 2) == 2 && program_count == 1 && c.front_ready);
    assert(cci_xfer(&front, pair, 2) == 2 && program_count == 1);
    assert(!c.transfer_lock && !pm_refs && writes == 3 && reads == 3);

    /* A timed-out write is returned to its caller exactly once. */
    expected_master = 1;
    write_result = -ETIMEDOUT;
    assert(cci_xfer(&rear, pair, 2) == -ETIMEDOUT && program_count == 2);
    assert(writes == 4 && reads == 3 && !c.transfer_lock && !pm_refs);
    expected_master = 0;
    inject_ack = false;
    assert(cci_xfer(&front, pair, 2) == -ETIMEDOUT && !c.front_ready);
    assert(writes == 5 && reads == 3 && !c.transfer_lock && !pm_refs);
    write_result = 0;
    assert(cci_xfer(&front, pair, 2) == -ETIMEDOUT && !c.front_ready);
    assert(writes == 5 && reads == 3 && !c.transfer_lock && !pm_refs);
    inject_ack = true;
    assert(cci_xfer(&front, pair, 2) == 2 && c.front_ready && program_count == 3);
    pm_result = -EIO;
    assert(cci_xfer(&front, pair, 2) == -EIO && !pm_refs && !c.transfer_lock);

}
'''
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'cci.c'
        exe = path.with_suffix('')
        path.write_text(harness)
        subprocess.run(['cc', '-std=c11', '-Wall', '-Werror', str(path), '-o', str(exe)],
                       check=True)
        subprocess.run([str(exe)], check=True)
    print('PASS: master reset, first front transfer, shared IRQ ownership and bounded timeout recovery')


if __name__ == '__main__':
    main()
