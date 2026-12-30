// the 32-bit processor and memory that the translated Puzzle Maker runs on
#include "runtime.h"
#undef esp
#include "memory.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef __EMSCRIPTEN__
#include <malloc.h>
#elif defined( _WIN32 )
#include <windows.h>
#else
#include <sys/mman.h>
#endif

uint8_t *pm_memory;
ptrdiff_t g_xbox_mem_offset;
int g_force_return;
uint32_t g_xbox_code_lo, g_xbox_code_hi;
uint32_t g_eax, g_ecx, g_edx, g_esp, g_ebx, g_esi, g_edi, g_ebp, g_fs_base, g_seh_ebp, g_eflags, g_mxcsr = 0x1F80;
double g_fp_stack[8];
int g_fp_top, g_df, g_fp_cmp;
uint16_t g_fp_control_word = 0x27F, g_fp_cc;
RecompXmm g_xmm0, g_xmm1, g_xmm2, g_xmm3, g_xmm4, g_xmm5, g_xmm6, g_xmm7;
volatile uint32_t g_icall_trace[ICALL_TRACE_SIZE], g_icall_trace_idx;
volatile uint64_t g_icall_count;
int32_t g_xbox_guest_cpu_preempt;

static void fail( const char *what, uint32_t va )
{
	fprintf( stderr, "Puzzle Maker: %s at %x\n", what, va );
	abort();
}
void recomp_icall_fail_log( uint32_t va ) { fail( "call to nowhere", va ); }
void recomp_icall_not_code_log( uint32_t va ) { fail( "call to nowhere", va ); }
void recomp_unimpl( const char *what, uint32_t va ) { fail( what, va ); }

void pm_commit( uint32_t va, uint32_t size )
{
#ifdef __EMSCRIPTEN__
	memset( G( va ), 0, size );
	if ( 0 )
#elif defined( _WIN32 )
	if ( !VirtualAlloc( G( va ), size, MEM_COMMIT, PAGE_READWRITE ) )
#else
	if ( mprotect( G( va ), size, PROT_READ | PROT_WRITE ) )
#endif
		fail( "out of memory", va );
}

void pm_memory_init( void )
{
#ifdef __EMSCRIPTEN__
	// browsers only spend memory on the parts that are used
	void *window = memalign( 1 << 16, PM_WINDOW_SIZE );
	if ( !window )
#elif defined( _WIN32 )
	void *window = VirtualAlloc( NULL, PM_WINDOW_SIZE, MEM_RESERVE, PAGE_NOACCESS );
	if ( !window )
#else
	void *window = mmap( NULL, PM_WINDOW_SIZE, PROT_NONE, MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, -1, 0 );
	if ( window == MAP_FAILED )
#endif
		fail( "no address space", 0 );
	pm_memory = (uint8_t *)( (uintptr_t)window - PM_WINDOW );
	g_xbox_mem_offset = (ptrdiff_t)pm_memory;
	pm_commit( PM_STACK, PM_STACK_END - PM_STACK );
	g_esp = PM_STACK_END - 64;
}

static void call_outside( uint32_t va, const struct pm_outside *outside )
{
	struct pm_call c = { 0 };
	c.ecx = g_ecx;
	c.eax_in = g_eax;
	c.args = (const uint32_t *)G( g_esp + 4 );
	if ( outside->floats_in > 0 )
	{
		c.st0 = g_fp_stack[g_fp_top];
		g_fp_top = ( g_fp_top + 1 ) & 7;
	}
	if ( outside->floats_in > 1 )
	{
		c.st1 = g_fp_stack[g_fp_top];
		g_fp_top = ( g_fp_top + 1 ) & 7;
	}
	c.xmm0d = g_xmm0.d[0];
	c.xmm1d = g_xmm1.d[0];
	c.xmm0f = g_xmm0.f[0];
	c.xmm1f = g_xmm1.f[0];
	int taken = outside->call( &c );
	g_eax = c.eax;
	g_edx = c.edx;
	if ( c.returns == PM_ST0 )
	{
		g_fp_top = ( g_fp_top + 7 ) & 7;
		g_fp_stack[g_fp_top] = c.st0;
	}
	else if ( c.returns == PM_XMM_FLOAT )
		g_xmm0.f[0] = c.xmm0f;
	else if ( c.returns == PM_XMM_DOUBLE )
		g_xmm0.d[0] = c.xmm0d;
	g_esp += 4 + 4 * taken;
}

void pm_import( uint32_t va ) { call_outside( va, pm_find_outside( va ) ); }

static uint32_t pending;
static void call_pending( void ) { pm_import( pending ); }
recomp_func_t recomp_lookup_manual( uint32_t va )
{
	if ( va < PM_OUTSIDE )
		return NULL;
	pending = va;
	return call_pending;
}
recomp_func_t recomp_lookup_kernel( uint32_t va ) { return NULL; }
recomp_func_t recomp_lookup( uint32_t va )
{
	unsigned low = 0, high = pm_function_count;
	while ( low < high )
	{
		unsigned middle = ( low + high ) / 2;
		if ( pm_functions[middle].va < va )
			low = middle + 1;
		else
			high = middle;
	}
	if ( low < pm_function_count && pm_functions[low].va == va )
		return pm_functions[low].call;
	pending = va;
	return call_pending;
}

uint32_t pm_stack_pointer( void ) { return g_esp; }

struct pm_result pm_enter( uint32_t va, uint32_t ecx, int returns_float, int count, const uint32_t *args )
{
	// the game can enter the library again from inside one of its calls
	uint32_t kept[] = { g_esp, g_ebx, g_esi, g_edi, g_ebp, g_ecx, g_edx, g_seh_ebp };
	g_esp = ( g_esp - 64 ) & ~15u;
	for ( int i = count; i--; )
	{
		g_esp -= 4;
		G32( g_esp ) = args[i];
	}
	g_esp -= 4;
	G32( g_esp ) = 0;
	g_ecx = ecx;
	recomp_lookup( va )();
	struct pm_result result = { g_eax, 0 };
	if ( returns_float )
	{
		result.st0 = g_fp_stack[g_fp_top];
		g_fp_top = ( g_fp_top + 1 ) & 7;
	}
	g_esp = kept[0];
	g_ebx = kept[1];
	g_esi = kept[2];
	g_edi = kept[3];
	g_ebp = kept[4];
	g_ecx = kept[5];
	g_edx = kept[6];
	g_seh_ebp = kept[7];
	return result;
}
