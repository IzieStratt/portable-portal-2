#import <AppKit/AppKit.h>

int GetCameraHousingHeight( int nWidth, int nHeight )
{
	for ( NSScreen *pScreen in [NSScreen screens] )
	{
		if ( pScreen.frame.size.width == nWidth && pScreen.frame.size.height == nHeight )
			// safeAreaInsets.top is shorter than the strip macos leaves out, its own modes below the housing are 16:10
			return pScreen.safeAreaInsets.top > 0 ? nHeight - nWidth * 10 / 16 : 0;
	}
	return 0;
}
