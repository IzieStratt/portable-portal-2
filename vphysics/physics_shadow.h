//========= Copyright Valve Corporation, All rights reserved. ============//
//
// Purpose: 
//
// $NoKeywords: $
//=============================================================================//

#ifndef PHYSICS_SHADOW_H
#define PHYSICS_SHADOW_H
#pragma once

class CPhysicsObject;
class IPhysicsShadowController;
class IPhysicsPlayerController;
struct vphysics_save_cshadowcontroller_t;

extern class CShadowController *CreateShadowController( CPhysicsObject *pObject, bool allowTranslation, bool allowRotation );
extern IPhysicsPlayerController *CreatePlayerController( CPhysicsObject *pObject, bool bPredicted );
extern void DestroyPlayerController( IPhysicsPlayerController *pController );


extern void ComputeController( IVP_U_Float_Point &currentSpeed, const IVP_U_Float_Point &delta, const IVP_U_Float_Point &maxSpeed, float scaleDelta, float damping );

#include "ivp_physics.hxx"
#include "physics_object.h"
#include "physics_prediction.h"
#include "vphysics/player_controller.h"
#include "ivp_core.hxx"
#include "ivp_listener_object.hxx"

struct shadowcontrol_params_t
{
	shadowcontrol_params_t() 
	{ 
		lastPosition.set_to_zero(); 
		lastImpulse.set_to_zero();
	}

	IVP_U_Point			targetPosition;
	IVP_U_Quat			targetRotation;
	IVP_U_Point			lastPosition;		// estimate for where the object should be, used to compute error for teleport
	IVP_U_Float_Point	lastImpulse;		// Impulse applied last frame
	float				maxAngular;
	float				maxDampAngular;
	float				maxSpeed;
	float				maxDampSpeed;
	float				dampFactor;
	float				teleportDistance;
};


class CShadowController : public IVP_Controller_Independent, public IPhysicsShadowController
{
public:
	CShadowController();
	CShadowController( CPhysicsObject *pObject, bool allowTranslation, bool allowRotation );
	~CShadowController( void );

	// ipion interfaces
    void do_simulation_controller( IVP_Event_Sim *es,IVP_U_Vector<IVP_Core> *cores);
    virtual IVP_CONTROLLER_PRIORITY get_controller_priority() { return IVP_CP_MOTION; }
	virtual const char *get_controller_name() { return "vphysics:shadow"; }

	void SetObject( IPhysicsObject *pObject );
	void Update( const Vector &position, const QAngle &angles, float secondsToArrival );
	void SetTarget( const Vector &position, const QAngle &angles, float secondsToArrival );
	void MaxSpeed( float maxSpeed, float maxAngularSpeed );
	virtual void StepUp( float height );
	virtual void SetTeleportDistance( float teleportDistance );
	virtual bool AllowsTranslation() { return m_allowsTranslation; }
	virtual bool AllowsRotation() { return m_allowsRotation; }

	virtual void GetLastImpulse( Vector *pOut )
	{
		ConvertPositionToHL( m_shadow.lastImpulse, *pOut );
	}
	bool IsEnabled() { return m_enabled; }
	void Enable( bool bEnable ) 
	{ 
		if ( m_enabled == bEnable )
			return;
		m_enabled = bEnable;
	}

	void WriteToTemplate( vphysics_save_cshadowcontroller_t &controllerTemplate );
	void InitFromTemplate( const vphysics_save_cshadowcontroller_t &controllerTemplate );
	
	virtual void SetPhysicallyControlled( bool isPhysicallyControlled ) { m_isPhysicallyControlled = isPhysicallyControlled; }
	virtual bool IsPhysicallyControlled() { return m_isPhysicallyControlled; }

	virtual void UseShadowMaterial( bool bUseShadowMaterial )
	{
		if ( !m_pObject )
			return;

		int current = m_pObject->GetMaterialIndexInternal();
		int target = bUseShadowMaterial ? MATERIAL_INDEX_SHADOW : m_savedMaterialIndex;
		if ( target != current )
		{
			m_pObject->SetMaterialIndex( target );
		}
	}

	virtual void ObjectMaterialChanged( int materialIndex )
	{
		if ( !m_pObject )
			return;
		m_savedMaterialIndex = materialIndex;
	}

	//Basically get the last inputs to IPhysicsShadowController::Update(), returns last input to timeOffset in Update()
	virtual float GetTargetPosition( Vector *pPositionOut, QAngle *pAnglesOut );

	virtual float GetTeleportDistance( void );
	virtual void GetMaxSpeed( float *pMaxSpeedOut, float *pMaxAngularSpeedOut );

private:
	void AttachObject( void );
	void DetachObject( void );

	CPhysicsObject		*m_pObject;
	float				m_secondsToArrival;
	unsigned short		m_savedMaterialIndex;
	bool				m_enabled : 1;
	bool				m_allowsTranslation : 1;
	bool				m_allowsRotation : 1;
	bool				m_isPhysicallyControlled : 1;
	shadowcontrol_params_t	m_shadow;
	float				m_savedMass;
	unsigned int		m_savedFlags;
	IVP_U_Float_Point	m_saveRot;
	IVP_U_Float_Point	m_savedRI;
};

const int MAX_LIST_NORMALS = 8;
class CNormalList
{
public:
	CNormalList() {}
	CNormalList( const CNormalList &other ) { m_Normals = other.m_Normals; }

	bool IsFull() { return m_Normals.Count() == MAX_LIST_NORMALS; }
	void AddNormal( const Vector &normal )
	{
		if ( IsFull() )
			return;

		for ( int i = m_Normals.Count(); --i >= 0; )
		{
			if ( DotProduct( m_Normals[i], normal ) > 0.99f )
				return;
		}
		m_Normals.AddToTail( normal );
	}

	bool HasPositiveProjection( const Vector &vec )
	{
		for ( int i = m_Normals.Count(); --i >= 0; )
		{
			if ( DotProduct( m_Normals[i], vec ) > 0 )
				return true;
		}
		return false;
	}

	// UNDONE: Handle the case better where we clamp to multiple planes
	// and still have a projection, but don't exceed limitVel.  Currently that will stop.
	// when this is done, remove the ground exception below.
	Vector ClampVector( const Vector &inVector, float limitVel );
private:
	CUtlVectorFixed<Vector, MAX_LIST_NORMALS>	m_Normals;
};

struct playercontrollerstate_t
{
	Vector			m_targetPosition;
	Vector			m_groundPosition;
	Vector			m_maxSpeed;
	Vector			m_lastImpulse;
	Vector			m_currentSpeed;
	Vector			m_gravity;
	float			m_secondsToArrival;
	CPhysicsObject	*m_pGround;
	float			m_limitVel;
	CNormalList		m_normals;
	bool			m_onGroundContact;
	bool			m_updatedSinceLast;
	bool			m_forceTeleport;
	bool			m_enable;
	bool			m_onground;
};

struct predictedplayercontrollerstate_t : public playercontrollerstate_t
{
	int				m_commandNum;
};

class CPlayerController : public CPredictedController, public IPhysicsPlayerController, public IVP_Listener_Object
{
public:
	CPlayerController( CPhysicsObject *pObject );
	~CPlayerController( void );

	// ipion interfaces
    void do_simulation_controller( IVP_Event_Sim *es,IVP_U_Vector<IVP_Core> *cores);
    virtual IVP_CONTROLLER_PRIORITY get_controller_priority() { return (IVP_CONTROLLER_PRIORITY) (IVP_CP_MOTION+1); }
	virtual const char *get_controller_name() { return "vphysics:player"; }

	void SetObject( IPhysicsObject *pObject );
	void SetEventHandler( IPhysicsPlayerControllerEvent *handler );
	void Update( const Vector& position, const Vector& velocity, float secondsToArrival, bool onground, IPhysicsObject *ground );
	void MaxSpeed( const Vector &velocity );
	bool IsInContact( void );
	virtual uint32 GetContactState( uint16 nGameFlags );
	virtual bool WasFrozen() 
	{ 	
		IVP_Real_Object *pivp = m_pObject->GetObject();
		IVP_Core *pCore = pivp->get_core();
		return pCore->temporarily_unmovable ? true : false;
	}

	void ForceTeleportToCurrentPosition()
	{
		m_forceTeleport = true;
	}

	int GetShadowPosition( Vector *position, QAngle *angles )
	{
		IVP_U_Matrix matrix;
		
		IVP_Environment *pEnv = m_pObject->GetObject()->get_environment();

		double psi = pEnv->get_next_PSI_time().get_seconds();
		m_pObject->GetObject()->calc_at_matrix( psi, &matrix );
		if ( angles )
		{
			ConvertRotationToHL( matrix, *angles );
		}
		if ( position )
		{
			ConvertPositionToHL( matrix.vv, *position );
		}

		return 1;
	}
	void GetShadowVelocity( Vector *velocity );
	virtual void GetLastImpulse( Vector *pOut )
	{
		ConvertPositionToHL( m_lastImpulse, *pOut );
	}

	virtual void StepUp( float height );
	virtual void Jump();
	virtual IPhysicsObject *GetObject() { return m_pObject; }

	virtual void SetPushMassLimit( float maxPushMass )
	{
		m_pushableMassLimit = maxPushMass;
	}

	virtual void SetPushSpeedLimit( float maxPushSpeed )
	{
		m_pushableSpeedLimit = maxPushSpeed;
	}

	virtual float GetPushMassLimit() { return m_pushableMassLimit; }
	virtual float GetPushSpeedLimit() { return m_pushableSpeedLimit; }

	// Object listener
	virtual void event_object_deleted( IVP_Event_Object *pEvent)
	{
		Assert( pEvent->real_object == m_pGround->GetObject() );
		m_pGround = NULL;
	}
	virtual void event_object_created( IVP_Event_Object *) {}
	virtual void event_object_revived( IVP_Event_Object *) {}
	virtual void event_object_frozen ( IVP_Event_Object *) {}

protected:
	void AttachObject( void );
	void DetachObject( void );
	int TryTeleportObject( void );
	void SetGround( CPhysicsObject *pGroundObject );

	CPhysicsObject		*m_pObject;
	IVP_U_Float_Point	m_saveRot;
	CPhysicsObject		*m_pGround;	// Uses object listener to clear - so ok to hold over frames

	IPhysicsPlayerControllerEvent	*m_handler;
	float				m_maxDeltaPosition;
	float				m_dampFactor;
	float				m_secondsToArrival;
	float				m_pushableMassLimit;
	float				m_pushableSpeedLimit;
	IVP_U_Point			m_targetPosition;
	IVP_U_Float_Point	m_groundPosition;
	IVP_U_Float_Point	m_maxSpeed;
	IVP_U_Float_Point	m_currentSpeed;
	IVP_U_Float_Point	m_lastImpulse;
	bool				m_enable : 1;
	bool				m_onground : 1;
	bool				m_forceTeleport : 1;
	bool				m_updatedSinceLast : 5;
};

class CPredictedPlayerController : public CPlayerController
{
public:
	CPredictedPlayerController( CPhysicsObject *pObject );

	void do_simulation_controller( IVP_Event_Sim *es, IVP_U_Vector<IVP_Core> *cores );

	void Update( const Vector& position, const Vector& velocity, float secondsToArrival, bool onground, IPhysicsObject *ground );
	void MaxSpeed( const Vector &velocity )
	{
		if ( m_pState )
		{
			m_current.m_maxSpeed = velocity;
		}
		else
		{
			CPlayerController::MaxSpeed( velocity );
		}
	}
	int GetShadowPosition( Vector *position, QAngle *angles )
	{
		if ( m_pState )
		{
			m_pObject->GetPosition( position, angles );
			return 1;
		}
		return CPlayerController::GetShadowPosition( position, angles );
	}
	void StepUp( float height )
	{
		if ( m_pState )
		{
			Vector position;
			m_pObject->GetPosition( &position, NULL );
			position.z += height;
			m_pObject->SetPosition( position, vec3_angle, true );
		}
		else
		{
			CPlayerController::StepUp( height );
		}
	}
	void GetShadowVelocity( Vector *velocity )
	{
		if ( m_pState )
		{
			m_pObject->GetVelocity( velocity, NULL );
		}
		else
		{
			CPlayerController::GetShadowVelocity( velocity );
		}
	}
	void GetLastImpulse( Vector *pOut )
	{
		if ( m_pState )
		{
			*pOut = m_current.m_lastImpulse;
		}
		CPlayerController::GetLastImpulse( pOut );
	}

	bool IsPredicted() { return true; }
	void SetPredictedList( predictedcontrollerlist_t *pList ) { m_pList = pList; }
	void SimulatePredicted( float deltaTime );

	void SetPredictionCommandNum( int commandNum, bool bNew );
	void RemoveBefore( int commandNum );

private:
	friend class CPlayerController;

	void SetGround( CPhysicsObject *pGroundObject );
	int TryTeleportObject( void );

	const playercontrollerstate_t					*m_pState;
	playercontrollerstate_t							m_current;
	CUtlVector<predictedplayercontrollerstate_t>	m_history;
	predictedcontrollerlist_t						*m_pList;
};

float ComputeShadowControllerHL( CPhysicsObject *pObject, const hlshadowcontrol_params_t &params, float secondsToArrival, float dt );
float ComputeShadowControllerIVP( IVP_Real_Object *pivp, shadowcontrol_params_t &params, float secondsToArrival, float dt );

#endif // PHYSICS_SHADOW_H
