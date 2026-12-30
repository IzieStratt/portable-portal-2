#pragma once
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

// the library sees 32-bit addresses in a private window of the process's memory
#define PM_STACK 0x11000000u
#define PM_STACK_END 0x11800000u
#define PM_HEAP 0x12000000u
#if UINTPTR_MAX > 0xFFFFFFFFu
#define PM_HEAP_END 0x40000000u
// every 32-bit address, so a bad one faults as it would in retail
#define PM_WINDOW 0u
#define PM_WINDOW_SIZE ( (size_t)1 << 32 )
#else
#define PM_HEAP_END 0x20000000u
#define PM_WINDOW 0x10000000u
#define PM_WINDOW_SIZE ( PM_HEAP_END - PM_WINDOW )
#endif
// addresses of functions outside the library, with no memory behind them
#define PM_OUTSIDE 0x40000000u

extern uint8_t *pm_memory;
// integers, because this wraps when the window lies below its 32-bit addresses
#define G( va ) ( (uint8_t *)( (uintptr_t)pm_memory + (uint32_t)( va ) ) )
#define G32( va ) ( *(uint32_t *)G( va ) )

void pm_memory_init( void );
void pm_commit( uint32_t va, uint32_t size );

// what a function outside the library gets
struct pm_call {
	uint32_t ecx, eax, edx, eax_in;
	const uint32_t *args;
	double st0, st1;
	double xmm0d, xmm1d;
	float xmm0f, xmm1f;
	int returns; // PM_ST0, PM_XMM_FLOAT or PM_XMM_DOUBLE for anything but eax and edx
};
enum { PM_ST0 = 1, PM_XMM_FLOAT, PM_XMM_DOUBLE };
struct pm_outside {
	// returns how many arguments it takes off the stack
	int ( *call )( struct pm_call * );
	int floats_in;
};
const struct pm_outside *pm_find_outside( uint32_t va );

struct pm_result {
	uint32_t eax;
	double st0;
};
struct pm_result pm_enter( uint32_t va, uint32_t ecx, int returns_float, int count, const uint32_t *args );
uint32_t pm_stack_pointer( void );

#ifdef __cplusplus
}
#endif
