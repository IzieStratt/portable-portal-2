#pragma once

#include <string>

// every file that the game writes, under its path in /game. in the browser's private storage, which outlives the page
#define STORED_FILES "/game/portal2/puzzles/written/"

// lists the server's files in /game and goes there
void MountContent();
// links the stored files into /game, and stores what is written from then on. only for the game, not for its map tools
void KeepWrittenFiles();
extern bool g_bKeepWrittenFiles;
// makes the folders above a file
void MakeFolders( const std::string &path );
