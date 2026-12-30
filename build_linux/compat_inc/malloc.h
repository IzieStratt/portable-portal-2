#pragma once
// The macOS port's compat header forwards to <malloc/malloc.h>; on Linux the
// system <malloc.h> is exactly what the leaked code expects (it declares
// malloc_usable_size). This file must NOT shadow it with a bare <stdlib.h>.
#include_next <malloc.h>
