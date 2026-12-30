//========= Copyright Valve Corporation, All rights reserved. ============//

#ifndef PHYSICS_PREDICTION_H
#define PHYSICS_PREDICTION_H
#ifdef _WIN32
#pragma once
#endif

#include "utlvector.h"
#include "ivp_controller.hxx"

class CPredictedController;

struct predictedcontrollers_t
{
	int	m_commandNum;
	int	m_first;
	int	m_count;
};

struct predictedcontrollerlist_t
{
	void AddController( CPredictedController *pController );
	void RemoveController( CPredictedController *pController );
	void RemoveBefore( int commandNum );
	void SimulatePredicted( int commandNum, float deltaTime );

	CUtlVector<CPredictedController *>	m_controllers;
	CUtlVector<predictedcontrollers_t>	m_history;
};

class CPredictedController : public IVP_Controller_Independent
{
public:
	virtual bool IsPredicted() { return false; }
	virtual void SetPredictedList( predictedcontrollerlist_t *pList ) {}
	virtual void SimulatePredicted( float deltaTime ) {}
};

#endif // PHYSICS_PREDICTION_H
