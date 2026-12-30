// visual c++'s rand, for modules without common/randoverride.cpp. a separate file so the linker can skip it

static unsigned s_Seed = 1;

extern "C" void srand( unsigned seed )
{
	s_Seed = seed;
}

extern "C" int rand()
{
	s_Seed = s_Seed * 214013 + 2531011;
	return ( s_Seed >> 16 ) & 0x7fff;
}
