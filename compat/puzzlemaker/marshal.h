// the game's headers that more than one of these files needs
#pragma once
#include <unordered_map>
#include <string>
#include "tier0/platform.h"
#include "cdll_int.h"
#include "iclientrenderable.h"
#include "istudiorender.h"
#include "engine/ivmodelrender.h"
#include "engine/ivmodelinfo.h"
#include "datacache/imdlcache.h"
#include "filesystem.h"
#include "materialsystem/imaterialsystem.h"
#include "puzzlemaker/puzzlemaker.h"
#include "host.h"

void PM_ReadFlashlight( uint32_t va, FlashlightState_t &state );
void PM_WriteFlashlight( uint32_t va, const FlashlightState_t &state );
