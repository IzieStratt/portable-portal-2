//========= Copyright © 1996-2005, Valve Corporation, All rights reserved. ============//
//
// Purpose: 
//
// $NoKeywords: $
//=============================================================================//
#if !defined( MODES_H )
#define MODES_H
#ifdef _WIN32
#pragma once
#endif

typedef struct vmode_s
{
	int			width;
	int			height;
	int			bpp;
	int			refreshRate;
} vmode_t;

// sdl fullscreen keeps the desktop's display mode, so a picture of another shape would be stretched
inline bool IsFullscreenShape( int width, int height, int screenWidth, int screenHeight )
{
	float flStretch = ( ( float )width * screenHeight ) / ( ( float )height * screenWidth );
	return flStretch > 0.99f && flStretch < 1.01f;
}

#endif // MODES_H
