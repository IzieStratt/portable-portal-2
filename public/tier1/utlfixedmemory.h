//===== Copyright � 1996-2005, Valve Corporation, All rights reserved. ======//
//
// Purpose: 
//
// $NoKeywords: $
//
// A growable memory class.
//===========================================================================//

#ifndef UTLFIXEDMEMORY_H
#define UTLFIXEDMEMORY_H

#ifdef _WIN32
#pragma once
#endif

#include "tier0/dbg.h"
#include "tier0/platform.h"

#ifdef _MSC_VER
#include <intrin.h>
#pragma intrinsic( _BitScanReverse )
#endif

#include "tier0/memalloc.h"
#include "tier0/memdbgon.h"

#pragma warning (disable:4100)
#pragma warning (disable:4514)

//-----------------------------------------------------------------------------

#ifdef UTLFIXEDMEMORY_TRACK
#define UTLFIXEDMEMORY_TRACK_ALLOC()		MemAlloc_RegisterAllocation( "||Sum of all UtlFixedMemory||", 0, NumAllocated() * sizeof(T), NumAllocated() * sizeof(T), 0 )
#define UTLFIXEDMEMORY_TRACK_FREE()		if ( !m_pMemory ) ; else MemAlloc_RegisterDeallocation( "||Sum of all UtlFixedMemory||", 0, NumAllocated() * sizeof(T), NumAllocated() * sizeof(T), 0 )
#else
#define UTLFIXEDMEMORY_TRACK_ALLOC()		((void)0)
#define UTLFIXEDMEMORY_TRACK_FREE()		((void)0)
#endif


//-----------------------------------------------------------------------------
// The CUtlFixedMemory class:
// A growable memory class that allocates non-sequential blocks, but is indexed sequentially
//-----------------------------------------------------------------------------
template< class T >
class CUtlFixedMemory
{
public:
	// constructor, destructor
	CUtlFixedMemory( int nGrowSize = 0, int nInitSize = 0 );
	~CUtlFixedMemory();

	// Set the size by which the memory grows
	void Init( int nGrowSize = 0, int nInitSize = 0 );

	// here to match CUtlMemory, but only used by ResetDbgInfo, so it can just return NULL
	T* Base() { return NULL; }
	const T* Base() const { return NULL; }

	class Iterator_t
	{
	public:
		Iterator_t( int i ) : m_nIndex( i ) {}
		int m_nIndex;

		bool operator==( const Iterator_t it ) const	{ return m_nIndex == it.m_nIndex; }
		bool operator!=( const Iterator_t it ) const	{ return m_nIndex != it.m_nIndex; }
	};
	Iterator_t First() const							{ return Iterator_t( IsIdxValid( 1 ) ? 1 : InvalidIndex() ); }
	Iterator_t Next( const Iterator_t &it ) const		{ return Iterator_t( IsIdxValid( it.m_nIndex + 1 ) ? it.m_nIndex + 1 : InvalidIndex() ); }
	int GetIndex( const Iterator_t &it ) const			{ return it.m_nIndex; }
	bool IsIdxAfter( int i, const Iterator_t &it ) const	{ return i > it.m_nIndex; }
	bool IsValidIterator( const Iterator_t &it ) const	{ return IsIdxValid( it.m_nIndex ); }
	Iterator_t InvalidIterator() const					{ return Iterator_t( InvalidIndex() ); }

	// element access
	T& operator[]( int i );
	const T& operator[]( int i ) const;
	T& Element( int i );
	const T& Element( int i ) const;

	// Can we use this index?
	bool IsIdxValid( int i ) const;

	// Specify the invalid ('null') index that we'll only return on failure
	static const int INVALID_INDEX = 0; // For use with COMPILE_TIME_ASSERT
	static int InvalidIndex() { return INVALID_INDEX; }

	// Size
	int NumAllocated() const;
	int Count() const { return NumAllocated(); }

	// Grows memory by at least num elements
	void Grow( int num = 1 );

	// Makes sure we've got at least this much memory
	void EnsureCapacity( int num );

	// Memory deallocation
	void Purge();

protected:
	// Fast swap
	void Swap( CUtlFixedMemory< T > &mem );

	T *Locate( int i ) const;

	// each block is twice the size of the one before, so 31 blocks cover every positive int
	T* m_pBlocks[31];
	int m_nBlocks;
	int m_nFirstBlockShift;
};

//-----------------------------------------------------------------------------
// constructor, destructor
//-----------------------------------------------------------------------------

template< class T >
CUtlFixedMemory<T>::CUtlFixedMemory( int nGrowSize, int nInitAllocationCount )
: m_nBlocks( 0 ), m_nFirstBlockShift( 0 )
{
	Init( nGrowSize, nInitAllocationCount );
}

template< class T >
CUtlFixedMemory<T>::~CUtlFixedMemory()
{
	Purge();
}


//-----------------------------------------------------------------------------
// Fast swap
//-----------------------------------------------------------------------------
template< class T >
void CUtlFixedMemory<T>::Swap( CUtlFixedMemory< T > &mem )
{
	for ( int i = 0; i < ARRAYSIZE( m_pBlocks ); ++i )
	{
		V_swap( m_pBlocks[i], mem.m_pBlocks[i] );
	}
	V_swap( m_nBlocks, mem.m_nBlocks );
	V_swap( m_nFirstBlockShift, mem.m_nFirstBlockShift );
}


//-----------------------------------------------------------------------------
// Set the size by which the memory grows - round up to the next power of 2
//-----------------------------------------------------------------------------
template< class T >
void CUtlFixedMemory<T>::Init( int nGrowSize /* = 0 */, int nInitSize /* = 0 */ )
{
	Purge();

	if ( nGrowSize <= 0 )
	{
		// Compute an allocation which is at least as big as a cache line...
		nGrowSize = ( 31 + sizeof( T ) ) / sizeof( T );
	}
	m_nFirstBlockShift = 0;
	while ( ( 1 << m_nFirstBlockShift ) < nGrowSize )
	{
		++m_nFirstBlockShift;
	}

	Grow( nInitSize );
}

//-----------------------------------------------------------------------------
// element access
//-----------------------------------------------------------------------------
template< class T >
inline T *CUtlFixedMemory<T>::Locate( int i ) const
{
	// biasing by the first block's size makes the top bit select the block and the rest the offset
	unsigned int nBiased = ( unsigned int )( i - 1 ) + ( 1u << m_nFirstBlockShift );
#ifdef _MSC_VER
	unsigned long nTopBit;
	_BitScanReverse( &nTopBit, nBiased );
#else
	int nTopBit = 31 - __builtin_clz( nBiased );
#endif
	return m_pBlocks[ nTopBit - m_nFirstBlockShift ] + ( nBiased - ( 1u << nTopBit ) );
}

template< class T >
inline T& CUtlFixedMemory<T>::operator[]( int i )
{
	Assert( IsIdxValid(i) );
	return *Locate( i );
}

template< class T >
inline const T& CUtlFixedMemory<T>::operator[]( int i ) const
{
	Assert( IsIdxValid(i) );
	return *Locate( i );
}

template< class T >
inline T& CUtlFixedMemory<T>::Element( int i )
{
	Assert( IsIdxValid(i) );
	return *Locate( i );
}

template< class T >
inline const T& CUtlFixedMemory<T>::Element( int i ) const
{
	Assert( IsIdxValid(i) );
	return *Locate( i );
}


//-----------------------------------------------------------------------------
// Size
//-----------------------------------------------------------------------------
template< class T >
inline int CUtlFixedMemory<T>::NumAllocated() const
{
	return ( int )( ( ( 1u << m_nBlocks ) - 1 ) << m_nFirstBlockShift );
}


//-----------------------------------------------------------------------------
// Is element index valid?
//-----------------------------------------------------------------------------
template< class T >
inline bool CUtlFixedMemory<T>::IsIdxValid( int i ) const
{
	return ( i > 0 ) && ( i <= NumAllocated() );
}

template< class T >
void CUtlFixedMemory<T>::Grow( int num )
{
	while ( num > 0 )
	{
		if ( m_nFirstBlockShift + m_nBlocks > 30 )
		{
			Error( "CUtlFixedMemory overflow!\n" );
		}

		MEM_ALLOC_CREDIT_CLASS();
		int nBlockSize = 1 << ( m_nFirstBlockShift + m_nBlocks );
		T *pBlock = ( T* )malloc( nBlockSize * sizeof( T ) );
		if ( !pBlock )
		{
			Error( "CUtlFixedMemory overflow!\n" );
		}
		m_pBlocks[ m_nBlocks++ ] = pBlock;
		num -= nBlockSize;
	}
}


//-----------------------------------------------------------------------------
// Makes sure we've got at least this much memory
//-----------------------------------------------------------------------------
template< class T >
inline void CUtlFixedMemory<T>::EnsureCapacity( int num )
{
	Grow( num - NumAllocated() );
}


//-----------------------------------------------------------------------------
// Memory deallocation
//-----------------------------------------------------------------------------
template< class T >
void CUtlFixedMemory<T>::Purge()
{
	for ( int i = 0; i < m_nBlocks; ++i )
	{
		free( m_pBlocks[i] );
	}
	m_nBlocks = 0;
}

#include "tier0/memdbgoff.h"

#endif // UTLFIXEDMEMORY_H
