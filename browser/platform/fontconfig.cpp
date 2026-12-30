#include <string.h>
#include "fontconfig/fontconfig.h"

#define FONT_FILE "/game/font.ttf"
#define FONT_FAMILY "DejaVu Sans"

static FcPattern *const FONT = (FcPattern *)1;

FcBool FcInit() { return 1; }
FcConfig *FcConfigGetCurrent() { return 0; }
FcPattern *FcPatternCreate() { return FONT; }
FcObjectSet *FcObjectSetCreate() { return 0; }
FcBool FcObjectSetAdd( FcObjectSet *, const char * ) { return 1; }

FcFontSet *FcFontList( FcConfig *, FcPattern *, FcObjectSet * )
{
	static FcPattern *fonts[] = { FONT };
	static FcFontSet set = { 1, 1, fonts };
	return &set;
}

FcResult FcPatternGetBool( const FcPattern *, const char *, int, FcBool *value )
{
	*value = 1;
	return FcResultMatch;
}

FcResult FcPatternGetString( const FcPattern *, const char *object, int, FcChar8 **value )
{
	*value = (FcChar8 *)( strcmp( object, FC_FILE ) ? FONT_FAMILY : FONT_FILE );
	return FcResultMatch;
}

FcBool FcPatternAdd( FcPattern *, const char *, FcValue, FcBool ) { return 1; }
FcBool FcConfigSubstitute( FcConfig *, FcPattern *, FcMatchKind ) { return 1; }
void FcDefaultSubstitute( FcPattern * ) {}

FcPattern *FcFontMatch( FcConfig *, FcPattern *, FcResult *result )
{
	*result = FcResultMatch;
	return FONT;
}

void FcFontSetDestroy( FcFontSet * ) {}
void FcObjectSetDestroy( FcObjectSet * ) {}
void FcPatternDestroy( FcPattern * ) {}
