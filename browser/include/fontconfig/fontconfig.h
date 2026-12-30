#pragma once
// the part of fontconfig that linuxfont.cpp uses, answered with one font by browser/platform/fontconfig.cpp

typedef unsigned char FcChar8;
typedef int FcBool;
typedef struct _FcPattern FcPattern;
typedef struct _FcConfig FcConfig;
typedef struct _FcObjectSet FcObjectSet;
typedef enum { FcTypeInteger = 1, FcTypeString = 3 } FcType;
typedef enum { FcMatchPattern } FcMatchKind;
typedef enum { FcResultMatch, FcResultNoMatch } FcResult;
typedef struct
{
	FcType type;
	union
	{
		const FcChar8 *s;
		int i;
	} u;
} FcValue;
typedef struct
{
	int nfont;
	int sfont;
	FcPattern **fonts;
} FcFontSet;

#define FC_FAMILY "family"
#define FC_FILE "file"
#define FC_FULLNAME "fullname"
#define FC_SCALABLE "scalable"
#define FC_SLANT "slant"
#define FC_WEIGHT "weight"
#define FC_WIDTH "width"
#define FC_WEIGHT_NORMAL 80
#define FC_WEIGHT_BOLD 200
#define FC_WIDTH_NORMAL 100
#define FC_SLANT_ROMAN 0
#define FC_SLANT_ITALIC 100

FcBool FcInit();
FcConfig *FcConfigGetCurrent();
FcPattern *FcPatternCreate();
FcObjectSet *FcObjectSetCreate();
FcBool FcObjectSetAdd( FcObjectSet *, const char * );
FcFontSet *FcFontList( FcConfig *, FcPattern *, FcObjectSet * );
FcResult FcPatternGetBool( const FcPattern *, const char *object, int, FcBool *value );
FcResult FcPatternGetString( const FcPattern *, const char *object, int, FcChar8 **value );
FcBool FcPatternAdd( FcPattern *, const char *, FcValue, FcBool );
FcBool FcConfigSubstitute( FcConfig *, FcPattern *, FcMatchKind );
void FcDefaultSubstitute( FcPattern * );
FcPattern *FcFontMatch( FcConfig *, FcPattern *, FcResult *result );
void FcFontSetDestroy( FcFontSet * );
void FcObjectSetDestroy( FcObjectSet * );
void FcPatternDestroy( FcPattern * );
