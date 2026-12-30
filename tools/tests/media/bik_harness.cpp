// Standalone harness for the built valve_avi.dylib (IBik "VBik001").
//
// Loads build_macos/game/bin/valve_avi.dylib through its CreateInterface
// factory and drives the real FFmpeg-backed IBik implementation exactly as
// the engine does (game/client/vgui_video.cpp, vgui_movie_display.cpp,
// portal2/gameui basemodpanel.cpp): CreateMaterial -> GetFrameSize /
// GetFrameRate / GetFrameCount / GetFrame -> Update (throttled by
// ReadyForSwap) -> DestroyMaterial. Decoded BGRA frames are captured
// through the ITextureRegenerator callback the implementation fills via
// materialsystem procedural textures; this harness supplies a capturing
// fake IMaterialSystem and a fake IFileSystem that maps the requested
// "media/<name>" path onto the retail media directory passed on the
// command line. SDL audio is never required: run with
// SDL_AUDIODRIVER=dummy so any Bink audio device opens silently.
//
// Usage:
//   bik_harness --dylib <valve_avi.dylib>
//               --media-dir <retail portal2/media dir>
//               --file <name.bik> [--flags loop|noaudio|none]
//               [--max-frames N] [--save-frames idx,idx,...]
//               [--save-dir <dir>] [--setframe N]
// Prints one JSON object (last line of stdout) describing the run.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>
#include <string>

#include "media_harness_common.h"
#include "avi/ibik.h"
#include "filesystem.h"
#include "materialsystem/imaterialsystem.h"
#include "materialsystem/imaterialsystemstub.h"
#include "materialsystem/imaterial.h"
#include "materialsystem/itexture.h"
#include "vtf/vtf.h"
#include "materialsystem/materialsystem_config.h"
#include "tier1/keyvalues.h"
#include "tier1/convar.h"
#include "tier0/platform.h"
class CFakeTexture; class CFakeMaterial;
static ITexture *NewFakeTexture( int w, int h );
static CFakeMaterial &FakeMaterialInst();
#include "interfaces/interfaces.h"

static std::string g_MediaDir;
static std::string g_LastRequested;
static std::vector<unsigned char> g_CapturedBGRA;
static int g_CapturedW = 0, g_CapturedH = 0;
static int g_DownloadCount = 0;

// Fake filesystem: only RelativePathToFullPath is exercised by the Bink
// resolver. Maps the requested path's basename onto <media-dir>.
class IBlockingFileItemList;
class CFakeFileSystem : public IFileSystem
{
public:
	virtual bool Connect( CreateInterfaceFn factory ) { (void)factory; return true; }
	virtual void Disconnect() {}
	virtual void *QueryInterface( const char *pInterfaceName ) { (void)pInterfaceName; return NULL; }
	virtual InitReturnVal_t Init() { return INIT_OK; }
	virtual void Shutdown() {}
	virtual const char *RelativePathToFullPath( const char *pFileName, const char *pPathID, char *pLocalPath, int localPathBufferSize, PathTypeFilter_t pathFilter, PathTypeQuery_t *pPathType )
	{
		(void)pPathID; (void)pathFilter; (void)pPathType;
		g_LastRequested = pFileName ? pFileName : "";
		if ( !pFileName )
			return NULL;
		const char *pBase = pFileName;
		for ( const char *p = pFileName; *p; ++p )
			if ( *p == '/' || *p == '\\' )
				pBase = p + 1;
		std::string full = g_MediaDir;
		if ( !full.empty() && full[full.size() - 1] != '/' )
			full += "/";
		full += pBase;
		if ( access( full.c_str(), F_OK ) != 0 )
			return NULL;
		snprintf( pLocalPath, localPathBufferSize, "%s", full.c_str() );
		return pLocalPath;
	}
	virtual int Read( void* pOutput, int size, FileHandle_t file ) { return 0; }
	virtual bool IsSteam() const { return false; }
	virtual int GetSearchPath( const char *pathID, bool bGetPackFiles, char *pPath, int nMaxLen ) { (void)pathID; (void)bGetPackFiles; (void)pPath; (void)nMaxLen; if ( pPath && nMaxLen > 0 ) pPath[0] = 0; return 0; }
	virtual FileHandle_t OpenEx( const char *pFileName, const char *pOptions, unsigned flags, const char *pathID, char **ppszResolvedFilename ) { (void)pFileName; (void)pOptions; (void)flags; (void)pathID; (void)ppszResolvedFilename; return FILESYSTEM_INVALID_HANDLE; }
	virtual void SetupPreloadData() {}
	virtual void DiscardPreloadData() {}
	virtual int Write( void const* pInput, int size, FileHandle_t file ) { return 0; }
	virtual FileHandle_t Open( const char *pFileName, const char *pOptions, const char *pathID ) { return FILESYSTEM_INVALID_HANDLE; }
	virtual void Close( FileHandle_t file ) {  }
	virtual void Seek( FileHandle_t file, int pos, FileSystemSeek_t seekType ) {  }
	virtual unsigned int Tell( FileHandle_t file ) { return 0; }
	virtual unsigned int Size( FileHandle_t file ) { return 0; }
	virtual unsigned int Size( const char *pFileName, const char *pPathID ) { return 0; }
	virtual void Flush( FileHandle_t file ) {  }
	virtual bool Precache( const char *pFileName, const char *pPathID ) { return false; }
	virtual bool FileExists( const char *pFileName, const char *pPathID ) { return false; }
	virtual bool IsFileWritable( char const *pFileName, const char *pPathID ) { return false; }
	virtual bool SetFileWritable( char const *pFileName, bool writable, const char *pPathID ) { return false; }
	virtual long GetFileTime( const char *pFileName, const char *pPathID ) { return 0; }
	virtual bool ReadFile( const char *pFileName, const char *pPath, CUtlBuffer &buf, int nMaxBytes, int nStartingByte, FSAllocFunc_t pfnAlloc ) { return false; }
	virtual bool WriteFile( const char *pFileName, const char *pPath, CUtlBuffer &buf ) { return false; }
	virtual bool UnzipFile( const char *pFileName, const char *pPath, const char *pDestination ) { return false; }
	virtual FilesystemMountRetval_t MountSteamContent( int nExtraAppId ) { return FILESYSTEM_MOUNT_OK; }
	virtual void AddSearchPath( const char *pPath, const char *pathID, SearchPathAdd_t addType ) {  }
	virtual bool RemoveSearchPath( const char *pPath, const char *pathID ) { return false; }
	virtual void RemoveAllSearchPaths( void ) {  }
	virtual void RemoveSearchPaths( const char *szPathID ) {  }
	virtual void MarkPathIDByRequestOnly( const char *pPathID, bool bRequestOnly ) {  }
	virtual bool AddPackFile( const char *fullpath, const char *pathID ) { return false; }
	virtual void RemoveFile( char const* pRelativePath, const char *pathID ) {  }
	virtual bool RenameFile( char const *pOldPath, char const *pNewPath, const char *pathID ) { return false; }
	virtual void CreateDirHierarchy( const char *path, const char *pathID ) {  }
	virtual bool IsDirectory( const char *pFileName, const char *pathID ) { return false; }
	virtual void FileTimeToString( char* pStrip, int maxCharsIncludingTerminator, long fileTime ) {  }
	virtual void SetBufferSize( FileHandle_t file, unsigned nBytes ) {  }
	virtual bool IsOk( FileHandle_t file ) { return false; }
	virtual bool EndOfFile( FileHandle_t file ) { return false; }
	virtual char * ReadLine( char *pOutput, int maxChars, FileHandle_t file ) { return NULL; }
	virtual int FPrintf( FileHandle_t file, const char *pFormat, ... ) { return 0; }
	virtual CSysModule * LoadModule( const char *pFileName, const char *pPathID, bool bValidatedDllOnly ) { return NULL; }
	virtual void UnloadModule( CSysModule *pModule ) {  }
	virtual const char * FindFirst( const char *pWildCard, FileFindHandle_t *pHandle ) { return ""; }
	virtual const char * FindNext( FileFindHandle_t handle ) { return ""; }
	virtual bool FindIsDirectory( FileFindHandle_t handle ) { return false; }
	virtual void FindClose( FileFindHandle_t handle ) {  }
	virtual const char * FindFirstEx( const char *pWildCard, const char *pPathID, FileFindHandle_t *pHandle ) { return ""; }
	virtual void FindFileAbsoluteList( CUtlVector< CUtlString > &outAbsolutePathNames, const char *pWildCard, const char *pPathID ) {  }
	virtual const char * GetLocalPath( const char *pFileName, char *pLocalPath, int localPathBufferSize ) { return ""; }
	virtual bool FullPathToRelativePath( const char *pFullpath, char *pRelative, int maxlen ) { return false; }
	virtual bool GetCurrentDirectory( char* pDirectory, int maxlen ) { return false; }
	virtual FileNameHandle_t FindOrAddFileName( char const *pFileName ) { return NULL; }
	virtual bool String( const FileNameHandle_t& handle, char *buf, int buflen ) { return false; }
	virtual FSAsyncStatus_t AsyncReadMultiple( const FileAsyncRequest_t *pRequests, int nRequests, FSAsyncControl_t *phControls ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncAppend( const char *pFileName, const void *pSrc, int nSrcBytes, bool bFreeMemory, FSAsyncControl_t *pControl ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncAppendFile( const char *pAppendToFileName, const char *pAppendFromFileName, FSAsyncControl_t *pControl ) { return FSASYNC_ERR_FAILURE; }
	virtual void AsyncFinishAll( int iToPriority ) {  }
	virtual void AsyncFinishAllWrites( void ) {  }
	virtual FSAsyncStatus_t AsyncFlush( void ) { return FSASYNC_ERR_FAILURE; }
	virtual bool AsyncSuspend( void ) { return false; }
	virtual bool AsyncResume( void ) { return false; }
	virtual FSAsyncStatus_t AsyncBeginRead( const char *pszFile, FSAsyncFile_t *phFile ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncEndRead( FSAsyncFile_t hFile ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncFinish( FSAsyncControl_t hControl, bool wait ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncGetResult( FSAsyncControl_t hControl, void **ppData, int *pSize ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncAbort( FSAsyncControl_t hControl ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncStatus( FSAsyncControl_t hControl ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncSetPriority( FSAsyncControl_t hControl, int newPriority ) { return FSASYNC_ERR_FAILURE; }
	virtual void AsyncAddRef( FSAsyncControl_t hControl ) {  }
	virtual void AsyncRelease( FSAsyncControl_t hControl ) {  }
	virtual WaitForResourcesHandle_t WaitForResources( const char *resourcelist ) { return NULL; }
	virtual bool GetWaitForResourcesProgress( WaitForResourcesHandle_t handle, float *progress, bool *complete ) { return false; }
	virtual void CancelWaitForResources( WaitForResourcesHandle_t handle ) {  }
	virtual int HintResourceNeed( const char *hintlist, int forgetEverything ) { return 0; }
	virtual bool IsFileImmediatelyAvailable( const char *pFileName ) { return false; }
	virtual void GetLocalCopy( const char *pFileName ) {  }
	virtual void PrintOpenedFiles( void ) {  }
	virtual void PrintSearchPaths( void ) {  }
	virtual void SetWarningFunc( void (*pfnWarning)( const char *fmt, ... ) ) {  }
	virtual void SetWarningLevel( FileWarningLevel_t level ) {  }
	virtual void AddLoggingFunc( void (*pfnLogFunc)( const char *fileName, const char *accessType ) ) {  }
	virtual void RemoveLoggingFunc( FileSystemLoggingFunc_t logFunc ) {  }
	virtual const FileSystemStatistics * GetFilesystemStatistics( void ) { return NULL; }
	virtual bool PrefetchFile( const char *pFileName, int nPriority, bool bPersist ) { return false; }
	virtual bool PrefetchFile( const char *pFileName, int nPriority, bool bPersist, int64 nOffset, int64 nSize ) { return false; }
	virtual void FlushCache( void ) {  }
	virtual void SuspendPrefetches( const char *pWhy ) {  }
	virtual void ResumePrefetches( const char * pWhy ) {  }
	virtual void OnSaveStateChanged( bool bSaving ) {  }
	virtual bool IsPrefetchingDone( void ) { return false; }
	virtual int ReadEx( void* pOutput, int sizeDest, int size, FileHandle_t file ) { return 0; }
	virtual int ReadFileEx( const char *pFileName, const char *pPath, void **ppBuf, bool bNullTerminate, bool bOptimalAlloc, int nMaxBytes, int nStartingByte, FSAllocFunc_t pfnAlloc ) { return 0; }
	virtual FileNameHandle_t FindFileName( char const *pFileName ) { return NULL; }
	virtual bool IsBlockingFileAccessEnabled( void ) const { return false; }
	virtual IBlockingFileItemList * RetrieveBlockingFileAccessInfo( void ) { return NULL; }
	// DiscardPreloadData defined above (added with SetupPreloadData)
	virtual KeyValues * LoadKeyValues( KeyValuesPreloadType_t type, char const *filename, char const *pPathID ) { return NULL; }
	virtual bool LoadKeyValues( KeyValues& head, KeyValuesPreloadType_t type, char const *filename, char const *pPathID ) { return false; }
	virtual FSAsyncStatus_t AsyncWrite( const char *pFileName, const void *pSrc, int nSrcBytes, bool bFreeMemory, bool bAppend, FSAsyncControl_t *pControl ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncWriteFile( const char *pFileName, const CUtlBuffer *pSrc, int nSrcBytes, bool bFreeMemory, bool bAppend, FSAsyncControl_t *pControl ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncReadMultipleCreditAlloc( const FileAsyncRequest_t *pRequests, int nRequests, const char *pszFile, int line, FSAsyncControl_t *phControls ) { return FSASYNC_ERR_FAILURE; }
	virtual FSAsyncStatus_t AsyncDirectoryScan( const char* pSearchSpec, bool recurseFolders, void* pContext, FSAsyncScanAddFunc_t pfnAdd, FSAsyncScanCompleteFunc_t pfnDone, FSAsyncControl_t *pControl ) { return FSASYNC_ERR_FAILURE; }
	virtual bool GetFileTypeForFullPath( char const *pFullPath, wchar_t *buf, size_t bufSizeInBytes ) { return false; }
	virtual bool ReadToBuffer( FileHandle_t hFile, CUtlBuffer &buf, int nMaxBytes, FSAllocFunc_t pfnAlloc ) { return false; }
	virtual bool GetOptimalIOConstraints( FileHandle_t hFile, unsigned *pOffsetAlign, unsigned *pSizeAlign, unsigned *pBufferAlign ) { return false; }
	virtual void * AllocOptimalReadBuffer( FileHandle_t hFile, unsigned nSize, unsigned nOffset ) { return NULL; }
	virtual void FreeOptimalReadBuffer( void * ) {  }
	virtual void BeginMapAccess( void ) {  }
	virtual void EndMapAccess( void ) {  }
	virtual bool FullPathToRelativePathEx( const char *pFullpath, const char *pPathId, char *pRelative, int maxlen ) { return false; }
	virtual int GetPathIndex( const FileNameHandle_t &handle ) { return 0; }
	virtual long GetPathTime( const char *pPath, const char *pPathID ) { return 0; }
	virtual DVDMode_t GetDVDMode( void ) { return DVDMODE_OFF; }
	virtual void EnableWhitelistFileTracking( bool bEnable ) {  }
	virtual void RegisterFileWhitelist( IFileList *pWantCRCList, IFileList *pAllowFromDiskList, IFileList **pFilesToReload ) {  }
	virtual void MarkAllCRCsUnverified( void ) {  }
	virtual void CacheFileCRCs( const char *pPathname, ECacheCRCType eType, IFileList *pFilter ) {  }
	virtual EFileCRCStatus CheckCachedFileCRC( const char *pPathID, const char *pRelativeFilename, CRC32_t *pCRC ) { return k_eFileCRCStatus_CantOpenFile; }
	virtual int GetUnverifiedCRCFiles( CUnverifiedCRCFile *pFiles, int nMaxFiles ) { return 0; }
	virtual int GetWhitelistSpewFlags( void ) { return 0; }
	virtual void SetWhitelistSpewFlags( int flags ) {  }
	virtual void InstallDirtyDiskReportFunc( FSDirtyDiskReportFunc_t func ) {  }
	virtual bool IsLaunchedFromXboxHDD( void ) { return false; }
	virtual bool IsInstalledToXboxHDDCache( void ) { return false; }
	virtual bool IsDVDHosted( void ) { return false; }
	virtual bool IsInstallAllowed( void ) { return false; }
	virtual int GetSearchPathID( char *pPath, int nMaxLen ) { return 0; }
	virtual bool FixupSearchPathsAfterInstall( void ) { return false; }
	virtual FSDirtyDiskReportFunc_t GetDirtyDiskReportFunc( void ) { return NULL; }
	virtual void AddVPKFile( char const *pszName, SearchPathAdd_t addType ) {  }
	virtual void RemoveVPKFile( char const *pszName ) {  }
	virtual void GetVPKFileNames( CUtlVector<CUtlString> &destVector ) {  }
	virtual void RemoveAllMapSearchPaths( void ) {  }
	virtual void SyncDvdDevCache( void ) {  }
	virtual bool GetStringFromKVPool( CRC32_t poolKey, unsigned int key, char *pOutBuff, int buflen ) { return false; }
	virtual bool DiscoverDLC( int iController ) { return false; }
	virtual int IsAnyDLCPresent( bool *pbDLCSearchPathMounted ) { return 0; }
	virtual bool GetAnyDLCInfo( int iDLC, unsigned int *pLicenseMask, wchar_t *pTitleBuff, int nOutTitleSize ) { return false; }
	virtual int IsAnyCorruptDLC( void ) { return 0; }
	virtual bool GetAnyCorruptDLCInfo( int iCorruptDLC, wchar_t *pTitleBuff, int nOutTitleSize ) { return false; }
	virtual bool AddDLCSearchPaths( void ) { return false; }
	virtual bool IsSpecificDLCPresent( unsigned int nDLCPackage ) { return false; }
	virtual void SetIODelayAlarm( float flThreshhold ) {  }
	virtual bool AddXLSPUpdateSearchPath( const void *pData, int nSize ) { return false; }
	virtual IIoStats * GetIoStats( void ) { return NULL; }
};

class CFakeMaterialSystem : public IMaterialSystemStub
{
public:
	virtual void SetRealMaterialSystem( IMaterialSystem *pSys ) { (void)pSys; }
	virtual bool Connect( CreateInterfaceFn factory ) { (void)factory; return true; }
	virtual void Disconnect() {}
	virtual void *QueryInterface( const char *pInterfaceName ) { (void)pInterfaceName; return NULL; }
	virtual InitReturnVal_t Init() { return INIT_OK; }
	virtual void Shutdown() {}
	virtual ITexture *CreateProceduralTexture( const char *pTextureName, const char *pTextureGroupName, int w, int h, ImageFormat fmt, int nFlags ) { (void)pTextureName; (void)pTextureGroupName; (void)fmt; (void)nFlags; return NewFakeTexture( w, h ); }
	virtual IMaterial *CreateMaterial( const char *pMaterialName, KeyValues *pVMTKeyValues ) { (void)pMaterialName; (void)pVMTKeyValues; return (IMaterial *)&FakeMaterialInst(); }
	virtual CreateInterfaceFn Init( char const* pShaderAPIDLL, IMaterialProxyFactory *pMaterialProxyFactory, CreateInterfaceFn fileSystemFactory, CreateInterfaceFn cvarFactory ) { return NULL; }
	virtual void SetShaderAPI( char const *pShaderAPIDLL ) {  }
	virtual void SetAdapter( int nAdapter, int nFlags ) {  }
	virtual void ModInit( void ) {  }
	virtual void ModShutdown( void ) {  }
	virtual void SetThreadMode( MaterialThreadMode_t mode, int nServiceThread ) {  }
	virtual MaterialThreadMode_t GetThreadMode( void ) { return MATERIAL_SINGLE_THREADED; }
	virtual bool IsRenderThreadSafe( void ) { return false; }
	virtual void ExecuteQueued( void ) {  }
	virtual IMaterialSystemHardwareConfig * GetHardwareConfig( const char *pVersion, int *returnCode ) { return NULL; }
	virtual bool UpdateConfig( bool bForceUpdate ) { return false; }
	virtual bool OverrideConfig( const MaterialSystem_Config_t &config, bool bForceUpdate ) { return false; }
	virtual const MaterialSystem_Config_t & GetCurrentConfigForVideoCard( void ) const { static MaterialSystem_Config_t s_cfg; return s_cfg; }
	virtual bool GetRecommendedConfigurationInfo( int nDXLevel, KeyValues * pKeyValues ) { return false; }
	virtual int GetDisplayAdapterCount( void ) const { return 0; }
	virtual int GetCurrentAdapter( void ) const { return 0; }
	virtual void GetDisplayAdapterInfo( int adapter, MaterialAdapterInfo_t& info ) const {  }
	virtual int GetModeCount( int adapter ) const { return 0; }
	virtual void GetModeInfo( int adapter, int mode, MaterialVideoMode_t& info ) const {  }
	virtual void AddModeChangeCallBack( ModeChangeCallbackFunc_t func ) {  }
	virtual void GetDisplayMode( MaterialVideoMode_t& mode ) const {  }
	virtual bool SetMode( void* hwnd, const MaterialSystem_Config_t &config ) { return false; }
	virtual bool SupportsMSAAMode( int nMSAAMode ) { return false; }
	virtual const MaterialSystemHardwareIdentifier_t & GetVideoCardIdentifier( void ) const { static MaterialSystemHardwareIdentifier_t s_id; return s_id; }
	virtual void SpewDriverInfo( void ) const {  }
	virtual void GetBackBufferDimensions( int &width, int &height ) const {  }
	virtual ImageFormat GetBackBufferFormat( void ) const { return IMAGE_FORMAT_RGBA8888; }
	virtual const AspectRatioInfo_t & GetAspectRatioInfo( void ) const { static AspectRatioInfo_t s_ari; return s_ari; }
	virtual bool SupportsHDRMode( HDRType_t nHDRModede ) { return false; }
	virtual bool AddView( void* hwnd ) { return false; }
	virtual void RemoveView( void* hwnd ) {  }
	virtual void SetView( void* hwnd ) {  }
	virtual void BeginFrame( float frameTime ) {  }
	virtual void EndFrame( void ) {  }
	virtual void Flush( bool flushHardware ) {  }
	virtual uint32 GetCurrentFrameCount( void ) { return 0; }
	virtual void SwapBuffers( void ) {  }
	virtual void EvictManagedResources( void ) {  }
	virtual void ReleaseResources( void ) {  }
	virtual void ReacquireResources( void ) {  }
	virtual void AddReleaseFunc( MaterialBufferReleaseFunc_t func ) {  }
	virtual void RemoveReleaseFunc( MaterialBufferReleaseFunc_t func ) {  }
	virtual void AddRestoreFunc( MaterialBufferRestoreFunc_t func ) {  }
	virtual void RemoveRestoreFunc( MaterialBufferRestoreFunc_t func ) {  }
	virtual void AddEndFrameCleanupFunc( EndFrameCleanupFunc_t func ) {  }
	virtual void RemoveEndFrameCleanupFunc( EndFrameCleanupFunc_t func ) {  }
	virtual void OnLevelShutdown( void ) {  }
	virtual bool AddOnLevelShutdownFunc( OnLevelShutdownFunc_t func, void * pUserData ) { return false; }
	virtual bool RemoveOnLevelShutdownFunc( OnLevelShutdownFunc_t func, void * pUserData ) { return false; }
	virtual void ResetTempHWMemory( bool bExitingLevel ) {  }
	virtual void HandleDeviceLost( void ) {  }
	virtual int ShaderCount( void ) const { return 0; }
	virtual int GetShaders( int nFirstShader, int nMaxCount, IShader **ppShaderList ) const { return 0; }
	virtual int ShaderFlagCount( void ) const { return 0; }
	virtual const char * ShaderFlagName( int nIndex ) const { return ""; }
	virtual void GetShaderFallback( const char *pShaderName, char *pFallbackShader, int nFallbackLength ) {  }
	virtual IMaterialProxyFactory * GetMaterialProxyFactory( void ) { return NULL; }
	virtual void SetMaterialProxyFactory( IMaterialProxyFactory* pFactory ) {  }
	virtual void EnableEditorMaterials( void ) {  }
	virtual void EnableGBuffers( void ) {  }
	virtual void SetInStubMode( bool bInStubMode ) {  }
	virtual void DebugPrintUsedMaterials( const char *pSearchSubString, bool bVerbose ) {  }
	virtual void DebugPrintUsedTextures( void ) {  }
	virtual void ToggleSuppressMaterial( char const* pMaterialName ) {  }
	virtual void ToggleDebugMaterial( char const* pMaterialName ) {  }
	virtual bool UsingFastClipping( void ) { return false; }
	virtual int StencilBufferBits( void ) { return 0; }
	virtual void UncacheAllMaterials( void ) {  }
	virtual void UncacheUnusedMaterials( bool bRecomputeStateSnapshots ) {  }
	virtual void CacheUsedMaterials( void ) {  }
	virtual void ReloadTextures( void ) {  }
	virtual void ReloadMaterials( const char *pSubString ) {  }
	virtual IMaterial * FindMaterial( char const* pMaterialName, const char *pTextureGroupName, bool complain, const char *pComplainPrefix ) { return NULL; }
	virtual bool IsMaterialLoaded( char const* pMaterialName ) { return false; }
	virtual MaterialHandle_t FirstMaterial( void ) const { return NULL; }
	virtual MaterialHandle_t NextMaterial( MaterialHandle_t h ) const { return NULL; }
	virtual MaterialHandle_t InvalidMaterial( void ) const { return NULL; }
	virtual IMaterial* GetMaterial( MaterialHandle_t h ) const { return NULL; }
	virtual int GetNumMaterials( void ) const { return 0; }
	virtual ITexture * FindTexture( char const* pTextureName, const char *pTextureGroupName, bool complain, int nAdditionalCreationFlags ) { return NULL; }
	virtual bool IsTextureLoaded( char const* pTextureName ) const { return false; }
	virtual void BeginRenderTargetAllocation( void ) {  }
	virtual void EndRenderTargetAllocation( void ) {  }
	virtual ITexture * CreateRenderTargetTexture( int w, int h, RenderTargetSizeMode_t sizeMode, ImageFormat format, MaterialRenderTargetDepth_t depth ) { return NULL; }
	virtual ITexture * CreateNamedRenderTargetTextureEx( const char *pRTName, int w, int h, RenderTargetSizeMode_t sizeMode, ImageFormat format, MaterialRenderTargetDepth_t depth, unsigned int textureFlags, unsigned int renderTargetFlags ) { return NULL; }
	virtual ITexture * CreateNamedRenderTargetTexture( const char *pRTName, int w, int h, RenderTargetSizeMode_t sizeMode, ImageFormat format, MaterialRenderTargetDepth_t depth, bool bClampTexCoords, bool bAutoMipMap ) { return NULL; }
	virtual ITexture * CreateNamedRenderTargetTextureEx2( const char *pRTName, int w, int h, RenderTargetSizeMode_t sizeMode, ImageFormat format, MaterialRenderTargetDepth_t depth, unsigned int textureFlags, unsigned int renderTargetFlags ) { return NULL; }
	virtual void BeginLightmapAllocation( void ) {  }
	virtual void EndLightmapAllocation( void ) {  }
	virtual void CleanupLightmaps( void ) {  }
	virtual int AllocateLightmap( int width, int height, int offsetIntoLightmapPage[2], IMaterial *pMaterial ) { return 0; }
	virtual int AllocateWhiteLightmap( IMaterial *pMaterial ) { return 0; }
	virtual void UpdateLightmap( int lightmapPageID, int lightmapSize[2], int offsetIntoLightmapPage[2], float *pFloatImage, float *pFloatImageBump1, float *pFloatImageBump2, float *pFloatImageBump3 ) {  }
	virtual int GetNumSortIDs( void ) { return 0; }
	virtual void GetSortInfo( MaterialSystem_SortInfo_t *sortInfoArray ) {  }
	virtual void GetLightmapPageSize( int lightmap, int *width, int *height ) const {  }
	virtual void ResetMaterialLightmapPageInfo( void ) {  }
	virtual bool IsStereoSupported( void ) { return false; }
	virtual bool IsStereoActiveThisFrame( void ) const { return false; }
	virtual void NVStereoUpdate( void ) {  }
	virtual void ClearBuffers( bool bClearColor, bool bClearDepth, bool bClearStencil ) {  }
	virtual void PersistDisplay( void ) {  }
	virtual void * GetD3DDevice( void ) { return NULL; }
	virtual bool OwnGPUResources( bool bEnable ) { return false; }
	virtual void TransmitScreenshotToVX( void ) {  }
	virtual uint32 EstablishGpuDataTransferCache( uint32 uiCacheOperation, ITexture *pReal, ITexture *pCache ) { return 0; }
	virtual void CompactRsxLocalMemory( char const *szReason ) {  }
	virtual void SetFlipPresentFrequency( int nNumVBlanks ) {  }
	virtual IMatRenderContext * GetRenderContext( void ) { return NULL; }
	virtual void BeginUpdateLightmaps( void ) {  }
	virtual void EndUpdateLightmaps( void ) {  }
	virtual MaterialLock_t Lock( void ) { return NULL; }
	virtual void Unlock( MaterialLock_t ) {  }
	virtual IMatRenderContext * CreateRenderContext( MaterialContextType_t type ) { return NULL; }
	virtual IMatRenderContext * SetRenderContext( IMatRenderContext * ) { return NULL; }
	virtual bool SupportsCSAAMode( int nNumSamples, int nQualityLevel ) { return false; }
	virtual void RemoveModeChangeCallBack( ModeChangeCallbackFunc_t func ) {  }
	virtual IMaterial * FindProceduralMaterial( const char *pMaterialName, const char *pTextureGroupName, KeyValues *pVMTKeyValues ) { return NULL; }
	virtual void AddTextureAlias( const char *pAlias, const char *pRealName ) {  }
	virtual void RemoveTextureAlias( const char *pAlias ) {  }
	virtual int AllocateDynamicLightmap( int lightmapSize[2], int *pOutOffsetIntoPage, int frameID ) { return 0; }
	virtual void SetExcludedTextures( const char *pScriptName ) {  }
	virtual void UpdateExcludedTextures( void ) {  }
	virtual bool IsInFrame( void ) const { return false; }
	virtual void CompactMemory( void ) {  }
	virtual void GetGPUMemoryStats( GPUMemoryStats &stats ) {  }
	virtual void ReloadFilesInList( IFileList *pFilesToReload ) {  }
	virtual bool GetTextureInformation( char const *szTextureName, MaterialTextureInfo_t &info ) const { return false; }
	virtual void FinishRenderTargetAllocation( void ) {  }
	virtual void ReEnableRenderTargetAllocation_IRealizeIfICallThisAllTexturesWillBeUnloadedAndLoadTimeWillSufferHorribly( void ) {  }
	virtual bool AllowThreading( bool bAllow, int nServiceThread ) { return false; }
	virtual bool GetRecommendedVideoConfig( KeyValues *pKeyValues ) { return false; }
	virtual IClientMaterialSystem* GetClientMaterialSystemInterface( void ) { return NULL; }
	virtual bool CanDownloadTextures( void ) const { return false; }
	virtual int GetNumLightmapPages( void ) const { return 0; }
	virtual void RegisterPaintmapDataManager( IPaintmapDataManager *pDataManager ) {  }
	virtual void BeginUpdatePaintmaps( void ) {  }
	virtual void EndUpdatePaintmaps( void ) {  }
	virtual void UpdatePaintmap( int paintmap, BYTE* pPaintData, int numRects, Rect_t* pRects ) {  }
	virtual ITexture * CreateNamedMultiRenderTargetTexture( const char *pRTName, int w, int h, RenderTargetSizeMode_t sizeMode, ImageFormat format, MaterialRenderTargetDepth_t depth, unsigned int textureFlags, unsigned int renderTargetFlags ) { return NULL; }
	virtual void RefreshFrontBufferNonInteractive( void ) {  }
	virtual uint32 GetFrameTimestamps( ApplicationPerformanceCountersInfo_t &apci, ApplicationInstantCountersInfo_t & aici ) { return 0; }
	virtual void SpinPresent( uint nFrames ) { (void)nFrames; }
	virtual void DoStartupShaderPreloading( void ) {}
};

class CFakeMaterial : public IMaterial
{
public:
	virtual const char * GetName( void ) const { return ""; }
	virtual const char * GetTextureGroupName( void ) const { return ""; }
	virtual PreviewImageRetVal_t GetPreviewImageProperties( int *width, int *height, ImageFormat *imageFormat, bool* isTranslucent ) const { return MATERIAL_NO_PREVIEW_IMAGE; }
	virtual PreviewImageRetVal_t GetPreviewImage( unsigned char *data, int width, int height, ImageFormat imageFormat ) const { return MATERIAL_NO_PREVIEW_IMAGE; }
	virtual int GetMappingWidth( void ) { return 0; }
	virtual int GetMappingHeight( void ) { return 0; }
	virtual int GetNumAnimationFrames( void ) { return 0; }
	virtual bool InMaterialPage( void ) { return false; }
	virtual void GetMaterialOffset( float *pOffset ) {  }
	virtual void GetMaterialScale( float *pScale ) {  }
	virtual IMaterial * GetMaterialPage( void ) { return NULL; }
	virtual IMaterialVar * FindVar( const char *varName, bool *found, bool complain ) { return NULL; }
	virtual void IncrementReferenceCount( void ) {  }
	virtual void DecrementReferenceCount( void ) {  }
	virtual int GetEnumerationID( void ) const { return 0; }
	virtual void GetLowResColorSample( float s, float t, float *color ) const {  }
	virtual void RecomputeStateSnapshots( void ) {  }
	virtual bool IsTranslucent( void ) { return false; }
	virtual bool IsAlphaTested( void ) { return false; }
	virtual bool IsVertexLit( void ) { return false; }
	virtual VertexFormat_t GetVertexFormat( void ) const { return NULL; }
	virtual bool HasProxy( void ) const { return false; }
	virtual bool UsesEnvCubemap( void ) { return false; }
	virtual bool NeedsTangentSpace( void ) { return false; }
	virtual bool NeedsPowerOfTwoFrameBufferTexture( bool bCheckSpecificToThisFrame ) { return false; }
	virtual bool NeedsFullFrameBufferTexture( bool bCheckSpecificToThisFrame ) { return false; }
	virtual bool NeedsSoftwareSkinning( void ) { return false; }
	virtual void AlphaModulate( float alpha ) {  }
	virtual void ColorModulate( float r, float g, float b ) {  }
	virtual void SetMaterialVarFlag( MaterialVarFlags_t flag, bool on ) {  }
	virtual bool GetMaterialVarFlag( MaterialVarFlags_t flag ) const { return false; }
	virtual void GetReflectivity( Vector& reflect ) {  }
	virtual bool GetPropertyFlag( MaterialPropertyTypes_t type ) { return false; }
	virtual bool IsTwoSided( void ) { return false; }
	virtual void SetShader( const char *pShaderName ) {  }
	virtual int GetNumPasses( void ) { return 0; }
	virtual int GetTextureMemoryBytes( void ) { return 0; }
	virtual void Refresh( void ) {  }
	virtual bool NeedsLightmapBlendAlpha( void ) { return false; }
	virtual bool NeedsSoftwareLighting( void ) { return false; }
	virtual int ShaderParamCount( void ) const { return 0; }
	virtual IMaterialVar ** GetShaderParams( void ) { return NULL; }
	virtual bool IsErrorMaterial( void ) const { return false; }
	virtual float GetAlphaModulation( void ) { return 0; }
	virtual void GetColorModulation( float *r, float *g, float *b ) {  }
	virtual bool IsTranslucentUnderModulation( float fAlphaModulation ) const { return false; }
	virtual IMaterialVar * FindVarFast( char const *pVarName, unsigned int *pToken ) { return NULL; }
	virtual void SetShaderAndParams( KeyValues *pKeyValues ) {  }
	virtual const char * GetShaderName( void ) const { return ""; }
	virtual void DeleteIfUnreferenced( void ) {  }
	virtual bool IsSpriteCard( void ) { return false; }
	virtual void CallBindProxy( void *proxyData, ICallQueue *pCallQueue ) {  }
	virtual void RefreshPreservingMaterialVars( void ) {  }
	virtual bool WasReloadedFromWhitelist( void ) { return false; }
};

class CFakeVTFTexture : public IVTFTexture
{
public:
	std::vector<unsigned char> m_Bits;
	int m_W = 0, m_H = 0;
	virtual ~CFakeVTFTexture() {}
	virtual bool Init( int nWidth, int nHeight, int nDepth, ImageFormat fmt, int nFlags, int iFrameCount, int nForceMipCount )
	{
		(void)nDepth; (void)fmt; (void)nFlags; (void)iFrameCount; (void)nForceMipCount;
		m_W = nWidth; m_H = nHeight;
		m_Bits.assign( (size_t)nWidth * nHeight * 4, 0 );
		return true;
	}
	virtual int Width() const { return m_W; }
	virtual int Height() const { return m_H; }
	virtual uint8 *ImageData( int iFrame, int iFace, int iMipLevel ) { (void)iFrame; (void)iFace; (void)iMipLevel; return m_Bits.empty() ? NULL : m_Bits.data(); }
	virtual uint8 *ImageData() { return m_Bits.empty() ? NULL : m_Bits.data(); }
	virtual uint8 *ImageData( int iFrame, int iFace, int iMipLevel, int x, int y, int z ) { (void)iFrame; (void)iFace; (void)iMipLevel; (void)x; (void)y; (void)z; return m_Bits.empty() ? NULL : m_Bits.data(); }
	virtual const Vector &Reflectivity() const { static Vector v; return v; }
	virtual void SetBumpScale( float flScale ) {  }
	virtual void SetReflectivity( const Vector &vecReflectivity ) {  }
	virtual void InitLowResImage( int nWidth, int nHeight, ImageFormat fmt ) {  }
	virtual void * SetResourceData( uint32 eType, void const *pData, size_t nDataSize ) { return NULL; }
	virtual void * GetResourceData( uint32 eType, size_t *pDataSize ) const { return NULL; }
	virtual bool HasResourceEntry( uint32 eType ) const { return false; }
	virtual unsigned int GetResourceTypes( uint32 *arrTypesBuffer, int numTypesBufferElems ) const { return 0; }
	virtual bool Unserialize( CUtlBuffer &buf, bool bHeaderOnly, int nSkipMipLevels ) { return false; }
	virtual bool Serialize( CUtlBuffer &buf ) { return false; }
	virtual void LowResFileInfo( int *pStartLocation, int *pSizeInBytes ) const {  }
	virtual void ImageFileInfo( int nFrame, int nFace, int nMip, int *pStartLocation, int *pSizeInBytes ) const {  }
	virtual int FileSize( int nMipSkipCount ) const { return 0; }
	virtual int Depth( void ) const { return 0; }
	virtual int MipCount( void ) const { return 0; }
	virtual int RowSizeInBytes( int nMipLevel ) const { return 0; }
	virtual int FaceSizeInBytes( int nMipLevel ) const { return 0; }
	virtual ImageFormat Format( void ) const { return IMAGE_FORMAT_BGRA8888; }
	virtual int FaceCount( void ) const { return 0; }
	virtual int FrameCount( void ) const { return 0; }
	virtual int Flags( void ) const { return 0; }
	virtual float BumpScale( void ) const { return 0; }
	virtual int LowResWidth( void ) const { return 0; }
	virtual int LowResHeight( void ) const { return 0; }
	virtual ImageFormat LowResFormat( void ) const { return IMAGE_FORMAT_BGRA8888; }
	virtual bool IsCubeMap( void ) const { return false; }
	virtual bool IsNormalMap( void ) const { return false; }
	virtual bool IsVolumeTexture( void ) const { return false; }
	virtual void ComputeMipLevelDimensions( int iMipLevel, int *pMipWidth, int *pMipHeight, int *pMipDepth ) const {  }
	virtual int ComputeMipSize( int iMipLevel ) const { return 0; }
	virtual void ComputeMipLevelSubRect( Rect_t* pSrcRect, int nMipLevel, Rect_t *pSubRect ) const {  }
	virtual int ComputeFaceSize( int iStartingMipLevel ) const { return 0; }
	virtual int ComputeTotalSize( void ) const { return 0; }
	virtual uint8 * LowResImageData( void ) { return NULL; }
	virtual void ConvertImageFormat( ImageFormat fmt, bool bNormalToDUDV, bool bNormalToDXT5GA ) {  }
	virtual void GenerateSpheremap( LookDir_t lookDir ) {  }
	virtual void GenerateHemisphereMap( uint8 *pSphereMapBitsRGBA, int targetWidth, int targetHeight, LookDir_t lookDir, int iFrame ) {  }
	virtual void FixCubemapFaceOrientation( void ) {  }
	virtual void GenerateMipmaps( void ) {  }
	virtual void PutOneOverMipLevelInAlpha( void ) {  }
	virtual void PremultAlphaWithMipFraction( void ) {  }
	virtual void ComputeReflectivity( void ) {  }
	virtual void ComputeAlphaFlags( void ) {  }
	virtual bool ConstructLowResImage( void ) { return false; }
	virtual void PostProcess( bool bGenerateSpheremap, LookDir_t lookDir, bool bAllowFixCubemapOrientation, bool bLoadedMiplevels ) {  }
	virtual void MatchCubeMapBorders( int iStage, ImageFormat finalFormat, bool bSkybox ) {  }
	virtual void SetAlphaTestThreshholds( float flBase, float flHighFreq ) {  }
	virtual bool IsPreTiled( void ) const { return false; }
	virtual int UpdateOrCreate( const char *pFilename, const char *pPathID, bool bForce ) { return 0; }
	virtual bool UnserializeFromBuffer( CUtlBuffer &buf, bool bBufferIsVolatile, bool bHeaderOnly, bool bPreloadOnly, int nMipSkipCount ) { return false; }
	virtual int FileSize( bool bPreloadOnly, int nMipSkipCount ) const { return 0; }
	virtual int MappingWidth( void ) const { return 0; }
	virtual int MappingHeight( void ) const { return 0; }
	virtual int MappingDepth( void ) const { return 0; }
	virtual int MipSkipCount( void ) const { return 0; }
	virtual uint8 * LowResImageSample( void ) { return NULL; }
	virtual void ReleaseImageMemory( void ) {  }
	virtual int GetImageOffset( void ) const { return 0; }
	virtual void SetPostProcessingSettings( VtfProcessingOptions const *pOptions ) {  }
};

class CFakeTexture : public ITexture
{
public:
	ITextureRegenerator *m_pRegen = NULL;
	CFakeVTFTexture *m_pVTF = NULL;
	int m_W = 0, m_H = 0;
	virtual const char * GetName( void ) const { return ""; }
	virtual int GetMappingWidth( void ) const { return m_W; }
	virtual int GetMappingHeight( void ) const { return m_H; }
	virtual int GetActualWidth( void ) const { return m_W; }
	virtual int GetActualHeight( void ) const { return m_H; }
	virtual void SetTextureRegenerator( ITextureRegenerator *pTextureRegen, bool releaseExisting ) { (void)releaseExisting; m_pRegen = pTextureRegen; }
	virtual void Download( Rect_t *pRect, int nAdditionalCreationFlags )
	{
		(void)pRect; (void)nAdditionalCreationFlags;
		g_DownloadCount++;
		if ( m_pRegen && m_pVTF )
		{
			m_pVTF->m_W = m_W; m_pVTF->m_H = m_H;
			if ( (int)m_pVTF->m_Bits.size() != m_W * m_H * 4 )
				m_pVTF->m_Bits.assign( (size_t)m_W * m_H * 4, 0 );
			m_pRegen->RegenerateTextureBits( this, m_pVTF, NULL );
			g_CapturedBGRA = m_pVTF->m_Bits;
			g_CapturedW = m_pVTF->m_W;
			g_CapturedH = m_pVTF->m_H;
		}
	}
	virtual int GetNumAnimationFrames( void ) const { return 0; }
	virtual bool IsTranslucent( void ) const { return false; }
	virtual bool IsMipmapped( void ) const { return false; }
	virtual void GetLowResColorSample( float s, float t, float *color ) const {  }
	virtual void * GetResourceData( uint32 eDataType, size_t *pNumBytes ) const { return NULL; }
	virtual void IncrementReferenceCount( void ) {  }
	virtual void DecrementReferenceCount( void ) {  }
	virtual int GetApproximateVidMemBytes( void ) const { return 0; }
	virtual bool IsError( void ) const { return false; }
	virtual bool IsVolumeTexture( void ) const { return false; }
	virtual int GetMappingDepth( void ) const { return 0; }
	virtual int GetActualDepth( void ) const { return 0; }
	virtual ImageFormat GetImageFormat( void ) const { return IMAGE_FORMAT_BGRA8888; }
	virtual bool IsRenderTarget( void ) const { return false; }
	virtual bool IsCubeMap( void ) const { return false; }
	virtual bool IsNormalMap( void ) const { return false; }
	virtual bool IsProcedural( void ) const { return false; }
	virtual bool IsDefaultPool( void ) const { return false; }
	virtual void DeleteIfUnreferenced( void ) {  }
	virtual bool ClearTexture( int r, int g, int b, int a ) { return false; }
	virtual void SwapContents( ITexture *pOther ) {  }
	virtual unsigned int GetFlags( void ) const { return 0; }
	virtual void ForceLODOverride( int iNumLodsOverrideUpOrDown ) {  }
	virtual void ForceExcludeOverride( int iExcludeOverride ) {  }
	virtual void AddDownsizedSubTarget( const char *szName, int iDownsizePow2, MaterialRenderTargetDepth_t depth ) {  }
	virtual void SetActiveSubTarget( const char *szName ) {  }
};
class CFakeTexture; class CFakeMaterial;
static CFakeMaterial &FakeMaterialInst();

static CFakeFileSystem g_FakeFS;
static CFakeMaterialSystem g_FakeMatsys;
static CFakeMaterial g_FakeMaterialInst;
static CFakeVTFTexture g_FakeVTF;
static ITexture *NewFakeTexture( int w, int h )
{
	CFakeTexture *pTexture = new CFakeTexture;
	pTexture->m_pVTF = &g_FakeVTF;
	pTexture->m_W = w;
	pTexture->m_H = h;
	return pTexture;
}
static CFakeMaterial &FakeMaterialInst() { return g_FakeMaterialInst; }
static int g_nReturnCode = 0;

static void *HarnessFactory( const char *pName, int *pReturnCode )
{
	if ( pReturnCode )
		*pReturnCode = 0;
	if ( !strcmp( pName, FILESYSTEM_INTERFACE_VERSION ) )
		return &g_FakeFS;
	if ( !strcmp( pName, MATERIAL_SYSTEM_INTERFACE_VERSION ) )
		return &g_FakeMatsys;
	return NULL;
}

static const char *ArgValue( int argc, char **argv, const char *pFlag, const char *pDefault )
{
	for ( int i = 1; i + 1 < argc; ++i )
		if ( !strcmp( argv[i], pFlag ) )
			return argv[i + 1];
	return pDefault;
}

int main( int argc, char **argv )
{
	const char *pDylib = ArgValue( argc, argv, "--dylib", "build_macos/game/bin/valve_avi.dylib" );
	const char *pMediaDir = ArgValue( argc, argv, "--media-dir", "" );
	const char *pFile = ArgValue( argc, argv, "--file", "" );
	const char *pFlagStr = ArgValue( argc, argv, "--flags", "none" );
	const char *pSaveDir = ArgValue( argc, argv, "--save-dir", "" );
	const char *pSaveFrames = ArgValue( argc, argv, "--save-frames", "" );
	int nMaxFrames = atoi( ArgValue( argc, argv, "--max-frames", "100000" ) );
	int nSetFrame = atoi( ArgValue( argc, argv, "--setframe", "-1" ) );
	g_MediaDir = pMediaDir;

	int nFlags = 0;
	if ( !strcmp( pFlagStr, "loop" ) )
		nFlags = BIK_LOOP;
	else if ( !strcmp( pFlagStr, "noaudio" ) )
		nFlags = BIK_NO_AUDIO;
	else if ( !strcmp( pFlagStr, "loop+preload" ) )
		nFlags = BIK_LOOP | BIK_PRELOAD;
	mkdir( pSaveDir, 0777 );

	void *hHandle = NULL;
	CreateInterfaceFn factory = LoadFactory( pDylib, &hHandle );
	if ( !factory )
	{
		printf( "{\"ok\":false,\"error\":\"factory\"}\n" );
		return 2;
	}
	IBik *pBik = (IBik *)factory( BIK_INTERFACE_VERSION, &g_nReturnCode );
	if ( !pBik )
	{
		printf( "{\"ok\":false,\"error\":\"no IBik\"}\n" );
		return 2;
	}
	pBik->Connect( HarnessFactory );
	BIKMaterial_t h = pBik->CreateMaterial( "MediaHarnessMat", pFile, "GAME", nFlags );
	if ( h == BIKMATERIAL_INVALID )
	{
		printf( "{\"ok\":false,\"error\":\"CreateMaterial failed\",\"requested\":\"%s\"}\n", g_LastRequested.c_str() );
		return 3;
	}
	int nW = 0, nH = 0;
	pBik->GetFrameSize( h, &nW, &nH );
	int nFpsInt = pBik->GetFrameRate( h );
	int nCount = pBik->GetFrameCount( h );
	float flU = 0, flV = 0;
	pBik->GetTexCoordRange( h, &flU, &flV );
	int nCur = pBik->GetFrame( h );

	std::vector<int> saveIdx;
	if ( pSaveFrames && pSaveFrames[0] )
	{
		std::string s = pSaveFrames;
		size_t pos = 0;
		while ( pos < s.size() )
		{
			size_t comma = s.find( ',', pos );
			saveIdx.push_back( atoi( s.substr( pos, comma - pos ).c_str() ) );
			if ( comma == std::string::npos )
				break;
			pos = comma + 1;
		}
	}
	if ( nSetFrame >= 0 )
		pBik->SetFrame( h, (float)nSetFrame );

	int nUpdates = 0;
	int nUpdateFalse = 0;
	int nFirstFalseAtFrame = -1;
	const int kMaxPolls = 400000;
	for ( int poll = 0; poll < kMaxPolls && nUpdates < nMaxFrames; ++poll )
	{
		int before = pBik->GetFrame( h );
		if ( !pBik->ReadyForSwap( h ) )
		{
			usleep( 200 );
			continue;
		}
		bool ok = pBik->Update( h );
		int after = pBik->GetFrame( h );
		if ( !ok )
		{
			nUpdateFalse++;
			if ( nFirstFalseAtFrame < 0 )
				nFirstFalseAtFrame = after;
			break;
		}
		if ( after != before )
		{
			nUpdates++;
			for ( size_t si = 0; si < saveIdx.size(); ++si )
			{
				if ( saveIdx[si] == after || saveIdx[si] == before || saveIdx[si] == after - 1 )
				{
					if ( !g_CapturedBGRA.empty() )
					{
						char path[1024];
						snprintf( path, sizeof( path ), "%s/frame_%04d.ppm", pSaveDir, saveIdx[si] );
						WritePPM( path, g_CapturedBGRA.data(), g_CapturedW, g_CapturedH );
						double mr, mg, mb, ma;
						FrameStats( g_CapturedBGRA.data(), g_CapturedW, g_CapturedH, &mr, &mg, &mb, &ma );
						printf( "FRAME idx=%d meanR=%.2f meanG=%.2f meanB=%.2f meanA=%.2f file=%s\n",
							saveIdx[si], mr, mg, mb, ma, path );
					}
				}
			}
			if ( (int)saveIdx.size() == 0 && nUpdates == 1 && pSaveDir[0] )
			{
				// Default: also grab the first decoded frame.
				char path[1024];
				snprintf( path, sizeof( path ), "%s/frame_%04d.ppm", pSaveDir, after );
				if ( !g_CapturedBGRA.empty() )
					WritePPM( path, g_CapturedBGRA.data(), g_CapturedW, g_CapturedH );
			}
		}
	}
	int nFinalFrame = pBik->GetFrame( h );
	pBik->DestroyMaterial( h );
	printf( "{\"ok\":true,\"file\":\"%s\",\"width\":%d,\"height\":%d,\"fps_int\":%d,\"frame_count\":%d,"
		"\"texcoord_u\":%.4f,\"texcoord_v\":%.4f,\"initial_frame\":%d,\"decoded_updates\":%d,"
		"\"update_false_seen\":%d,\"first_false_frame\":%d,\"final_frame\":%d,\"downloads\":%d,"
		"\"capture_w\":%d,\"capture_h\":%d}\n",
		pFile, nW, nH, nFpsInt, nCount, flU, flV, nCur, nUpdates,
		nUpdateFalse, nFirstFalseAtFrame, nFinalFrame, g_DownloadCount,
		g_CapturedW, g_CapturedH );
	return 0;
}
