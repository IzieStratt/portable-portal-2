#pragma once

// the settings that the page keeps for a polished build
extern "C" int Page_GetRenderScale();				// percent
extern "C" void Page_SetRenderScale( int percent );
extern "C" int Page_IsFullscreen();
extern "C" void Page_SetFullscreen( int fullscreen );
