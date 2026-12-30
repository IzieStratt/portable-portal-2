#include "functions.h"
/* the runtime looks calls up by itself */
void pm_outside_at(uint32_t va) {}
/* only the editor's timing reads this */
uint64_t xbox_ReadTimeStampCounter(void) { return 0; }
