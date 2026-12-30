/* takes the place of compat/puzzlemaker/runtime.c and runs Valve's machine code itself, in a 32-bit Windows program */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include "functions.h"

uint8_t *pm_memory;
uint32_t left_esp;
uint8_t xmm[128] __attribute__((aligned(16)));

void pm_commit(uint32_t va, uint32_t size) {
    if (!VirtualAlloc((void *)va, size, MEM_RESERVE | MEM_COMMIT, PAGE_EXECUTE_READWRITE)) {
        fprintf(stderr, "address %x is taken\n", va);
        abort();
    }
}
void pm_memory_init(void) {
    pm_commit(PM_STACK, PM_STACK_END - PM_STACK);
    pm_commit(PM_OUTSIDE, 0x10000);
}

/* r is what pushal left, then the address, the return address and the arguments */
__attribute__((used)) void outside(uint32_t *r) {
    const struct pm_outside *f = pm_find_outside(r[8]);
    struct pm_call c = {0};
    c.ecx = r[6];
    c.eax_in = r[7];
    c.args = r + 10;
    if (f->floats_in > 0)
        __asm__ volatile("fstpl %0" : "=m"(c.st0));
    if (f->floats_in > 1)
        __asm__ volatile("fstpl %0" : "=m"(c.st1));
    memcpy(&c.xmm0d, xmm, 8);
    memcpy(&c.xmm1d, xmm + 16, 8);
    memcpy(&c.xmm0f, xmm, 4);
    memcpy(&c.xmm1f, xmm + 16, 4);
    int taken = f->call(&c);
    r[7] = c.eax;
    r[5] = c.edx;
    if (c.returns == PM_XMM_FLOAT)
        memcpy(xmm, &c.xmm0f, 4);
    if (c.returns == PM_XMM_DOUBLE)
        memcpy(xmm, &c.xmm0d, 8);
    if (c.returns == PM_ST0)
        __asm__ volatile("fldl %0" ::"m"(c.st0));
    uint32_t back = r[9];
    r[9 + taken] = back;
    left_esp = (uint32_t)&r[9 + taken];
}
__asm__(".globl _call_outside\n_call_outside:\n pushal\n movl %esp,%ebx\n"
        " movups %xmm0,_xmm\n movups %xmm1,_xmm+16\n movups %xmm2,_xmm+32\n movups %xmm3,_xmm+48\n"
        " movups %xmm4,_xmm+64\n movups %xmm5,_xmm+80\n movups %xmm6,_xmm+96\n movups %xmm7,_xmm+112\n"
        " andl $-16,%esp\n subl $16,%esp\n movl %ebx,(%esp)\n call _outside\n"
        " movups _xmm,%xmm0\n movups _xmm+16,%xmm1\n movups _xmm+32,%xmm2\n movups _xmm+48,%xmm3\n"
        " movups _xmm+64,%xmm4\n movups _xmm+80,%xmm5\n movups _xmm+96,%xmm6\n movups _xmm+112,%xmm7\n"
        " movl %ebx,%esp\n popal\n movl _left_esp,%esp\n ret\n");
extern char call_outside[];

/* push va; jmp call_outside */
void pm_outside_at(uint32_t va) {
    uint8_t *p = G(va);
    uint32_t distance = (uint32_t)call_outside - (va + 10);
    p[0] = 0x68;
    memcpy(p + 1, &va, 4);
    p[5] = 0xE9;
    memcpy(p + 6, &distance, 4);
}

uint32_t in_esp, in_ecx, in_va, out_eax, own_esp, lost;
uint16_t control = 0x27F;
__asm__(".globl _enter\n_enter:\n pushal\n movl %esp,_own_esp\n fninit\n fldcw _control\n cld\n"
        " movl _in_esp,%esp\n movl _in_ecx,%ecx\n movl $0x11,%ebx\n movl $0x22,%esi\n movl $0x33,%edi\n movl $0x44,%ebp\n"
        " xorl %eax,%eax\n xorl %edx,%edx\n call *_in_va\n movl %eax,_out_eax\n"
        " xorl $0x11,%ebx\n xorl $0x22,%esi\n xorl $0x33,%edi\n xorl $0x44,%ebp\n"
        " orl %ebx,%esi\n orl %esi,%edi\n orl %edi,%ebp\n movl %ebp,_lost\n movl _own_esp,%esp\n popal\n ret\n");
void enter(void);
struct pm_result pm_enter(uint32_t va, uint32_t ecx, int returns_float, int count, const uint32_t *args) {
    in_esp = PM_STACK_END - 0x10000 - 4 * count;
    memcpy(G(in_esp), args, 4 * count);
    in_ecx = ecx;
    in_va = va;
    enter();
    struct pm_result r = {out_eax, 0};
    if (returns_float)
        __asm__ volatile("fstpl %0" : "=m"(r.st0));
    __asm__ volatile("fninit");
    if (lost) {
        fprintf(stderr, "%x did not keep its caller's registers\n", va);
        abort();
    }
    return r;
}
