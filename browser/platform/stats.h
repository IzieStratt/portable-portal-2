#pragma once

// what a slow frame can wait for
enum Wait_t { WAIT_SHADERS, WAIT_TEXTURES, WAIT_BUFFERS, WAIT_READS, WAIT_WRITES, WAIT_QUERIES, WAIT_LOCKS, WAIT_COUNT };

// adds the time until it goes out of scope, if the game's main thread waits
class CWait
{
public:
	CWait( Wait_t kind );
	~CWait();
private:
	Wait_t m_kind;
	double m_flStart;
};

void Stats_FrameEnd();
