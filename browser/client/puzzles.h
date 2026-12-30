#pragma once

namespace BaseModUI { class CBaseModFrame; }

void Puzzles_Import();
// call it every frame. it opens the list of puzzles after an import, or says what is wrong
void Puzzles_FinishImport( BaseModUI::CBaseModFrame *pMenu, void ( *pfnClosed )() );
// true once for the puzzle that was just imported
bool Puzzles_IsImported( const char *pFileName );
void Puzzles_Export( const char *pFileName, BaseModUI::CBaseModFrame *pMenu, void ( *pfnClosed )() );
