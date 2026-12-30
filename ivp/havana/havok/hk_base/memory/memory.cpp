#include <hk_base/base.h>
#include "tier0/memalloc.h"

void* hk_Memory::allocate(int size, hk_MEMORY_CLASS cl)
{
	return g_pMemAlloc->Alloc( size );
}

void hk_Memory::deallocate(void* p, int size, hk_MEMORY_CLASS cl)
{
	g_pMemAlloc->Free( p );
}

hk_Memory *hk_Memory::get_instance()
{
	static hk_Memory s_memory_instance;
	return &s_memory_instance;
}
