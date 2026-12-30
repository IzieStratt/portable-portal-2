//========= Copyright Valve Corporation, All rights reserved. ============//
//
// Purpose: 
//
// $NoKeywords: $
//
//=============================================================================//
#include "cbase.h"
#include <ctype.h>

#include "vcollide_parse_private.h"

#include "tier1/strtools.h" 
#include "vphysics/collision_set.h"
#include "vphysics/constraints.h"
#include "vphysics/vehicles.h"
#include "filesystem_helpers.h"
#include "bspfile.h"
#include "utlbuffer.h"
// memdbgon must be the last include file in a .cpp file!!!
#include "tier0/memdbgon.h"

static void ReadVector( const char *pString, Vector& out )
{
	float x, y, z;
	sscanf( pString, "%f %f %f", &x, &y, &z );
	out[0] = x;
	out[1] = y;
	out[2] = z;
}

static void ReadAngles( const char *pString, QAngle& out )
{
	float x, y, z;
	sscanf( pString, "%f %f %f", &x, &y, &z );
	out[0] = x;
	out[1] = y;
	out[2] = z;
}


static void ReadVector4D( const char *pString, Vector4D& out )
{
	float x, y, z, w;
	sscanf( pString, "%f %f %f %f", &x, &y, &z, &w );
	out[0] = x;
	out[1] = y;
	out[2] = z;
	out[3] = w;
}

class CVPhysicsParse : public IVPhysicsKeyParser
{
public:
				~CVPhysicsParse() {}

				CVPhysicsParse( const char *pKeyData );
	void		NextBlock( void );

	const char *GetCurrentBlockName( void );
	bool		Finished( void );
	void		ParseSolid( solid_t *pSolid, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseFluid( fluid_t *pFluid, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseRagdollConstraint( constraint_ragdollparams_t *pConstraint, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseSurfaceTable( int *table, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseSurfaceTablePacked( CUtlVector<char> &out );
	void		ParseVehicle( vehicleparams_t *pVehicle, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseCollisionRules( ragdollcollisionrules_t *pRules, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseRagdollAnimatedFriction( ragdollanimatedfriction_t *pFriction, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseCustom( void *pCustom, IVPhysicsKeyHandler *unknownKeyHandler );
	void		SkipBlock( void ) { ParseCustom(NULL, NULL); }

private:
	void		ParseVehicleAxle( vehicle_axleparams_t &axle );
	void		ParseVehicleWheel( vehicle_wheelparams_t &wheel );
	void		ParseVehicleSuspension( vehicle_suspensionparams_t &suspension );
	void		ParseVehicleBody( vehicle_bodyparams_t &body );
	void		ParseVehicleEngine( vehicle_engineparams_t &engine );
	void		ParseVehicleEngineBoost( vehicle_engineparams_t &engine );
	void		ParseVehicleSteering( vehicle_steeringparams_t &steering );

	const char *m_pText;
	char m_blockName[MAX_KEYVALUE];
};


CVPhysicsParse::CVPhysicsParse( const char *pKeyData )
{
	m_pText = pKeyData;
	NextBlock();
}

void CVPhysicsParse::NextBlock( void )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( !Q_strcmp(value, "{") )
		{
			Q_strcpy( m_blockName, key );
			return;
		}
	}
}


const char *CVPhysicsParse::GetCurrentBlockName( void )
{
	if ( m_pText )
		return m_blockName;

	return NULL;
}


bool CVPhysicsParse::Finished( void )
{
	if ( m_pText )
		return false;

	return true;
}


void CVPhysicsParse::ParseSolid( solid_t *pSolid, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];
	key[0] = 0;

	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pSolid );
	}
	else
	{
		memset( pSolid, 0, sizeof(*pSolid) );
	}
	
	// disable these until the ragdoll is created
	pSolid->params.enableCollisions = false;

	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}

		if ( !Q_stricmp( key, "index" ) )
		{
			pSolid->index = atoi(value);
		}
		else if ( !Q_stricmp( key, "name" ) )
		{
			Q_strncpy( pSolid->name, value, sizeof(pSolid->name) );
		}
		else if ( !Q_stricmp( key, "parent" ) )
		{
			Q_strncpy( pSolid->parent, value, sizeof(pSolid->parent) );
		}
		else if ( !Q_stricmp( key, "surfaceprop" ) )
		{
			Q_strncpy( pSolid->surfaceprop, value, sizeof(pSolid->surfaceprop) );
		}
		else if ( !Q_stricmp( key, "mass" ) )
		{
			pSolid->params.mass = atof(value);
		}
		else if ( !Q_stricmp( key, "massCenterOverride" ) )
		{
			ReadVector( value, pSolid->massCenterOverride );
			pSolid->params.massCenterOverride = &pSolid->massCenterOverride;
		}
		else if ( !Q_stricmp( key, "inertia" ) )
		{
			pSolid->params.inertia = atof(value);
		}
		else if ( !Q_stricmp( key, "damping" ) )
		{
			pSolid->params.damping = atof(value);
		}
		else if ( !Q_stricmp( key, "rotdamping" ) )
		{
			pSolid->params.rotdamping = atof(value);
		}
		else if ( !Q_stricmp( key, "volume" ) )
		{
			pSolid->params.volume = atof(value);
		}
		else if ( !Q_stricmp( key, "drag" ) )
		{
			pSolid->params.dragCoefficient = atof(value);
		}
		else if ( !Q_stricmp( key, "rollingdrag" ) )
		{
			//pSolid->params.rollingDrag = atof(value);
		}
		else
		{
			if ( unknownKeyHandler )
			{
				unknownKeyHandler->ParseKeyValue( pSolid, key, value );
			}
		}
	}
}

void CVPhysicsParse::ParseRagdollConstraint( constraint_ragdollparams_t *pConstraint, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pConstraint );
	}
	else
	{
		memset( pConstraint, 0, sizeof(*pConstraint) );
		pConstraint->childIndex = -1;
		pConstraint->parentIndex = -1;
	}

	// BUGBUG: xmin/xmax, ymin/ymax, zmin/zmax specify clockwise rotations.  
	// BUGBUG: HL rotations are counter-clockwise, so reverse these limits at some point!!!
	pConstraint->useClockwiseRotations = true;

	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}

		if ( !Q_stricmp( key, "parent" ) )
		{
			pConstraint->parentIndex = atoi( value );
		}
		else if ( !Q_stricmp( key, "child" ) )
		{
			pConstraint->childIndex = atoi( value );
		}
		else if ( !Q_stricmp( key, "xmin" ) )
		{
			pConstraint->axes[0].minRotation = atof( value );
		}
		else if ( !Q_stricmp( key, "xmax" ) )
		{
			pConstraint->axes[0].maxRotation = atof( value );
		}
		else if ( !Q_stricmp( key, "xfriction" ) )
		{
			pConstraint->axes[0].angularVelocity = 0;
			pConstraint->axes[0].torque = atof( value );
		}
		else if ( !Q_stricmp( key, "ymin" ) )
		{
			pConstraint->axes[1].minRotation = atof( value );
		}
		else if ( !Q_stricmp( key, "ymax" ) )
		{
			pConstraint->axes[1].maxRotation = atof( value );
		}
		else if ( !Q_stricmp( key, "yfriction" ) )
		{
			pConstraint->axes[1].angularVelocity = 0;
			pConstraint->axes[1].torque = atof( value );
		}
		else if ( !Q_stricmp( key, "zmin" ) )
		{
			pConstraint->axes[2].minRotation = atof( value );
		}
		else if ( !Q_stricmp( key, "zmax" ) )
		{
			pConstraint->axes[2].maxRotation = atof( value );
		}
		else if ( !Q_stricmp( key, "zfriction" ) )
		{
			pConstraint->axes[2].angularVelocity = 0;
			pConstraint->axes[2].torque = atof( value );
		}
		else
		{
			if ( unknownKeyHandler )
			{
				unknownKeyHandler->ParseKeyValue( pConstraint, key, value );
			}
		}
	}
}


void CVPhysicsParse::ParseFluid( fluid_t *pFluid, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	pFluid->index = -1;
	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pFluid );
	}
	else
	{
		memset( pFluid, 0, sizeof(*pFluid) );
		// HACKHACK: This is a reasonable default even though it is hardcoded
		strcpy( pFluid->surfaceprop, "water" );
	}

	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}

		if ( !Q_stricmp( key, "index" ) )
		{
			pFluid->index = atoi( value );
		}
		else if ( !Q_stricmp( key, "damping" ) )
		{
			pFluid->params.damping = atof( value );
		}
		else if ( !Q_stricmp( key, "surfaceplane" ) )
		{
			ReadVector4D( value, pFluid->params.surfacePlane );
		}
		else if ( !Q_stricmp( key, "currentvelocity" ) )
		{
			ReadVector( value, pFluid->params.currentVelocity );
		}
		else if ( !Q_stricmp( key, "contents" ) )
		{
			pFluid->params.contents = atoi( value );
		}
		else if ( !Q_stricmp( key, "surfaceprop" ) )
		{
			Q_strncpy( pFluid->surfaceprop, value, sizeof(pFluid->surfaceprop) );
		}
		else
		{
			if ( unknownKeyHandler )
			{
				unknownKeyHandler->ParseKeyValue( pFluid, key, value );
			}
		}
	}
}


void CVPhysicsParse::ParseCollisionRules( ragdollcollisionrules_t *pRules, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];
	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}
		if ( !Q_stricmp( key, "selfcollisions" ) )
		{
			pRules->bSelfCollisions = false;
		}
		else if ( !Q_stricmp( key, "collisionpair" ) )
		{
			if ( pRules->bSelfCollisions )
			{
				char token[256];
				const char *pStr = nexttoken( token, sizeof( token ), value, ',' );
				int index0 = atoi( token );
				nexttoken( token, sizeof( token ), pStr, ',' );
				int index1 = atoi( token );
				pRules->pCollisionSet->EnableCollisions( index0, index1 );
			}
		}
		else if ( unknownKeyHandler )
		{
			unknownKeyHandler->ParseKeyValue( pRules, key, value );
		}
	}
}

void CVPhysicsParse::ParseRagdollAnimatedFriction( ragdollanimatedfriction_t *pFriction, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];
	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pFriction );
	}
	else
	{
		Q_memset( pFriction, 0, sizeof(*pFriction) );
	}
	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}
		if ( !Q_stricmp( key, "animfrictionmin" ) )
			pFriction->minFriction = atof( value );
		else if ( !Q_stricmp( key, "animfrictionmax" ) )
			pFriction->maxFriction = atof( value );
		else if ( !Q_stricmp( key, "animfrictiontimein" ) )
			pFriction->timeIn = atof( value );
		else if ( !Q_stricmp( key, "animfrictiontimeout" ) )
			pFriction->timeOut = atof( value );
		else if ( !Q_stricmp( key, "animfrictiontimehold" ) )
			pFriction->timeHold = atof( value );
		else if ( unknownKeyHandler )
			unknownKeyHandler->ParseKeyValue( pFriction, key, value );
	}
}

void CVPhysicsParse::ParseSurfaceTable( int *table, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}

		int propIndex = physprops->GetSurfaceIndex( key );
		int tableIndex = atoi(value);
		if ( tableIndex < 128 )
		{
			table[tableIndex] = propIndex;
		}
	}
}

void CVPhysicsParse::ParseSurfaceTablePacked( CUtlVector<char> &out )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	int lastIndex = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}

		int len = Q_strlen( key );
		int outIndex = out.AddMultipleToTail( len + 1 );
		memcpy( &out[outIndex], key, len+1 );
		int tableIndex = atoi(value);
		Assert( tableIndex == lastIndex + 1);
		lastIndex = tableIndex;
	}
}

void CVPhysicsParse::ParseVehicleAxle( vehicle_axleparams_t &axle )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	memset( &axle, 0, sizeof(axle) );
	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;

		// parse subchunks
		if ( value[0] == '{' )
		{
			if ( !Q_stricmp( key, "wheel" ) )
			{
				ParseVehicleWheel( axle.wheels );
			}
			else if ( !Q_stricmp( key, "suspension" ) )
			{
				ParseVehicleSuspension( axle.suspension );
			}
			else
			{
				SkipBlock();
			}
		}
		else if ( !Q_stricmp( key, "offset" ) )
		{
			ReadVector( value, axle.offset );
		}
		else if ( !Q_stricmp( key, "wheeloffset" ) )
		{
			ReadVector( value, axle.wheelOffset );
		}
		else if ( !Q_stricmp( key, "torquefactor" ) )
		{
			axle.torqueFactor = atof( value );
		}
		else if ( !Q_stricmp( key, "brakefactor" ) )
		{
			axle.brakeFactor = atof( value );
		}
	}
}

void CVPhysicsParse::ParseVehicleWheel( vehicle_wheelparams_t &wheel )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;
		
		if ( !Q_stricmp( key, "radius" ) )
		{
			wheel.radius = atof( value );
		}
		else if ( !Q_stricmp( key, "mass" ) )
		{
			wheel.mass = atof( value );
		}
		else if ( !Q_stricmp( key, "inertia" ) )
		{
			wheel.inertia = atof(value);
		}
		else if ( !Q_stricmp( key, "damping" ) )
		{
			wheel.damping = atof( value );
		}
		else if ( !Q_stricmp( key, "rotdamping" ) )
		{
			wheel.rotdamping = atof( value );
		}
		else if ( !Q_stricmp( key, "frictionscale" ) )
		{
			wheel.frictionScale = atof( value );
		}
		else if ( !Q_stricmp( key, "material" ) )
		{
			wheel.materialIndex = physprops->GetSurfaceIndex( value );
		}
		else if ( !Q_stricmp( key, "skidmaterial" ) )
		{
			wheel.skidMaterialIndex = physprops->GetSurfaceIndex( value );
		}
		else if ( !Q_stricmp( key, "brakematerial" ) )
		{
			wheel.brakeMaterialIndex = physprops->GetSurfaceIndex( value );
		}
	}
}


void CVPhysicsParse::ParseVehicleSuspension( vehicle_suspensionparams_t &suspension )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;
		
		if ( !Q_stricmp( key, "springconstant" ) )
		{
			suspension.springConstant = atof( value );
		}
		else if ( !Q_stricmp( key, "springdamping" ) )
		{
			suspension.springDamping = atof( value );
		}
		else if ( !Q_stricmp( key, "stabilizerconstant" ) )
		{
			suspension.stabilizerConstant = atof( value );
		}
		else if ( !Q_stricmp( key, "springdampingcompression" ) )
		{
			suspension.springDampingCompression = atof( value );
		}
		else if ( !Q_stricmp( key, "maxbodyforce" ) )
		{
			suspension.maxBodyForce = atof( value );
		}
	}
}


void CVPhysicsParse::ParseVehicleBody( vehicle_bodyparams_t &body )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;
		
		if ( !Q_stricmp( key, "massCenterOverride" ) )
		{
			ReadVector( value, body.massCenterOverride );
		}
		else if ( !Q_stricmp( key, "addgravity" ) )
		{
			body.addGravity = atof( value );
		}
		else if ( !Q_stricmp( key, "maxAngularVelocity" ) )
		{
			body.maxAngularVelocity = atof( value );
		}
		else if ( !Q_stricmp( key, "massOverride" ) )
		{
			body.massOverride = atof( value );
		}
		else if ( !Q_stricmp( key, "tiltforce" ) )
		{
			body.tiltForce = atof( value );
		}
		else if ( !Q_stricmp( key, "tiltforceheight" ) )
		{
			body.tiltForceHeight = atof( value );
		}
		else if ( !Q_stricmp( key, "countertorquefactor" ) )
		{
			body.counterTorqueFactor = atof( value );
		}
		else if ( !Q_stricmp( key, "keepuprighttorque" ) )
		{
			body.keepUprightTorque = atof( value );
		}
	}
}


void CVPhysicsParse::ParseVehicleEngineBoost( vehicle_engineparams_t &engine )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;
		// parse subchunks
		if ( !Q_stricmp( key, "force" ) )
		{
			engine.boostForce = atof( value );
		}
		else if ( !Q_stricmp( key, "duration" ) )
		{
			engine.boostDuration = atof( value );
		}
		else if ( !Q_stricmp( key, "delay" ) )
		{
			engine.boostDelay = atof( value );
		}
		else if ( !Q_stricmp( key, "maxspeed" ) )
		{
			engine.boostMaxSpeed = atof( value );
		}
		else if ( !Q_stricmp( key, "torqueboost" ) )
		{
			engine.torqueBoost = atoi( value ) != 0 ? true : false;
		}

	}
}

void CVPhysicsParse::ParseVehicleEngine( vehicle_engineparams_t &engine )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;
		// parse subchunks
		if ( value[0] == '{' )
		{
			if ( !Q_stricmp( key, "boost" ) )
			{
				ParseVehicleEngineBoost( engine );
			}
			else
			{
				SkipBlock();
			}
		}
		else if ( !Q_stricmp( key, "gear" ) )
		{
			engine.gearRatio[engine.gearCount] = atof( value );
			engine.gearCount++;
		}
		else if ( !Q_stricmp( key, "horsepower" ) )
		{
			engine.horsepower = atof( value );
		}
		else if ( !Q_stricmp( key, "maxSpeed" ) )
		{
			engine.maxSpeed = atof( value );
		}
		else if ( !Q_stricmp( key, "maxReverseSpeed" ) )
		{
			engine.maxRevSpeed = atof( value );
		}
		else if ( !Q_stricmp( key, "axleratio" ) )
		{
			engine.axleRatio = atof( value );
		}
		else if ( !Q_stricmp( key, "maxRPM" ) )
		{
			engine.maxRPM = atof( value );
		}
		else if ( !Q_stricmp( key, "throttleTime" ) )
		{
			engine.throttleTime = atof( value );
		}
		else if ( !Q_stricmp( key, "AutoTransmission" ) )
		{
			engine.isAutoTransmission = atoi( value ) != 0 ? true : false;
		}
		else if ( !Q_stricmp( key, "shiftUpRPM" ) )
		{
			engine.shiftUpRPM = atof( value );
		}
		else if ( !Q_stricmp( key, "shiftDownRPM" ) )
		{
			engine.shiftDownRPM = atof( value );
		}
		else if ( !Q_stricmp( key, "autobrakeSpeedGain" ) )
		{
			engine.autobrakeSpeedGain = atof( value );
		}
		else if ( !Q_stricmp( key, "autobrakeSpeedFactor" ) )
		{
			engine.autobrakeSpeedFactor = atof( value );
		}
	}
}


void CVPhysicsParse::ParseVehicleSteering( vehicle_steeringparams_t &steering )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
			return;
		// parse subchunks
		if ( !Q_stricmp( key, "degreesSlow" ) )
		{
			steering.degreesSlow = atof( value );
		}
		else if ( !Q_stricmp( key, "degreesFast" ) )
		{
			steering.degreesFast = atof( value );
		}
		else if ( !Q_stricmp( key, "degreesBoost" ) )
		{
			steering.degreesBoost = atof( value );
		}
		else if ( !Q_stricmp( key, "fastcarspeed" ) )
		{
			steering.speedFast = atof( value );
		}
		else if ( !Q_stricmp( key, "slowcarspeed" ) )
		{
			steering.speedSlow = atof( value );
		}
		else if ( !Q_stricmp( key, "slowsteeringrate" ) )
		{
			steering.steeringRateSlow = atof( value );
		}
		else if ( !Q_stricmp( key, "faststeeringrate" ) )
		{
			steering.steeringRateFast = atof( value );
		}
		else if ( !Q_stricmp( key, "steeringRestRateSlow" ) )
		{
			steering.steeringRestRateSlow = atof( value );
		}
		else if ( !Q_stricmp( key, "steeringRestRateFast" ) )
		{
			steering.steeringRestRateFast = atof( value );
		}
		else if ( !Q_stricmp( key, "throttleSteeringRestRateFactor" ) )
		{
			steering.throttleSteeringRestRateFactor = atof( value );
		}
		else if ( !Q_stricmp( key, "boostSteeringRestRateFactor" ) )
		{
			steering.boostSteeringRestRateFactor = atof( value );
		}
		else if ( !Q_stricmp( key, "boostSteeringRateFactor" ) )
		{
			steering.boostSteeringRateFactor = atof( value );
		}
		else if ( !Q_stricmp( key, "steeringExponent" ) )
		{
			steering.steeringExponent = atof( value );
		}
		else if ( !Q_stricmp( key, "turnThrottleReduceSlow" ) )
		{
			steering.turnThrottleReduceSlow = atof( value );
		}
		else if ( !Q_stricmp( key, "turnThrottleReduceFast" ) )
		{
			steering.turnThrottleReduceFast = atof( value );
		}
		else if ( !Q_stricmp( key, "brakeSteeringRateFactor" ) )
		{
			steering.brakeSteeringRateFactor = atof( value );
		}
		else if ( !Q_stricmp( key, "powerSlideAccel" ) )
		{
			steering.powerSlideAccel = atof( value );
		}
		else if ( !Q_stricmp( key, "skidallowed" ) )
		{
			steering.isSkidAllowed = atoi( value ) != 0 ? true : false;
		}
		else if ( !Q_stricmp( key, "dustcloud" ) )
		{
			steering.dustCloud = atoi( value ) != 0 ? true : false;
		}
	}
}

void CVPhysicsParse::ParseVehicle( vehicleparams_t *pVehicle, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pVehicle );
	}
	else
	{
		memset( pVehicle, 0, sizeof(*pVehicle) );
	}

	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );
		if ( key[0] == '}' )
		{
			NextBlock();
			return;
		}

		// parse subchunks
		if ( value[0] == '{' )
		{
			if ( !Q_stricmp( key, "axle" ) )
			{
				ParseVehicleAxle( pVehicle->axles[pVehicle->axleCount] );
				pVehicle->axleCount++;
			}
			else if ( !Q_stricmp( key, "body" ) )
			{
				ParseVehicleBody( pVehicle->body );
			}
			else if ( !Q_stricmp( key, "engine" ) )
			{
				ParseVehicleEngine( pVehicle->engine );
			}
			else if ( !Q_stricmp( key, "steering" ) )
			{
				ParseVehicleSteering( pVehicle->steering );
			}
			else
			{
				SkipBlock();
			}
		}
		else if ( !Q_stricmp( key, "wheelsperaxle" ) )
		{
			pVehicle->wheelsPerAxle = atoi( value );
		}
	}
}

void CVPhysicsParse::ParseCustom( void *pCustom, IVPhysicsKeyHandler *unknownKeyHandler )
{
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];

	key[0] = 0;
	int indent = 0;
	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pCustom );
	}

	while ( m_pText )
	{
		m_pText = ParseKeyvalue( m_pText, key, value );

		if ( m_pText )
		{
			if ( key[0] == '{' )
			{
				indent++;
			}
			else if ( value[0] == '{' )
			{
				// They've got a named block here
				// Increase our indent, and let them parse the key
				indent++;
				if ( unknownKeyHandler )
				{
					unknownKeyHandler->ParseKeyValue( pCustom, key, value );
				}
			}
			else if ( key[0] == '}' )
			{
				indent--;
				if ( indent < 0 )
				{
					NextBlock();
					return;
				}
			}
			else
			{
				if ( unknownKeyHandler )
				{
					unknownKeyHandler->ParseKeyValue( pCustom, key, value );
				}
			}
		}
	}
}

enum packedkeytype_t
{
	PACKED_KEY_INT = 1,
	PACKED_KEY_FLOAT,
	PACKED_KEY_VECTOR,
	PACKED_KEY_STRING,
	PACKED_KEY_INT_PAIR,
	PACKED_KEY_VECTOR4D,
};

enum
{
	PACKED_KEY_IGNORED = 1,
	PACKED_KEY_AS_TEXT = 2,
};

struct packedkey_t
{
	const char	*m_pName;
	int			m_offset;
	int			m_type;
	int			m_flags;
	int			m_size;
	void		(*m_pfnParsed)( void *pData );
};

struct packedblock_t
{
	const char	*m_pName;
	packedkey_t	*m_pKeys;
	int			m_keyCount;
};

enum
{
	PACKED_TOKEN_KEY = 0,
	PACKED_TOKEN_BLOCK_START,
	PACKED_TOKEN_BLOCK_END,
};

struct packedtoken_t
{
	unsigned short	m_type;
	unsigned short	m_block;
	unsigned short	m_key;
	unsigned short	m_value;
};

#define PACKED_VCOLLIDE_VERSION 0x100

struct packedvcollide_t
{
	int				m_version;
	unsigned short	m_tokenCount;
	unsigned short	m_stringCount;
	unsigned short	m_valueSize;
	unsigned short	m_valueOffset;

	const packedtoken_t *Tokens() const { return (const packedtoken_t *)( this + 1 ); }
	const unsigned short *StringOffsets() const { return (const unsigned short *)( Tokens() + m_tokenCount ); }
	const char *Strings() const { return (const char *)( StringOffsets() + m_stringCount ); }
	const char *Values() const { return (const char *)this + m_valueOffset; }
};

struct packedpair_t
{
	short	m_index0;
	short	m_index1;
};

class CPackedCollisionRulesHandler : public IVPhysicsKeyHandler
{
public:
	virtual void ParseKeyValue( void *pData, const char *pKey, const char *pValue )
	{
		m_pHandler->ParseKeyValue( m_pRules, pKey, pValue );
	}
	virtual void SetDefaults( void *pData ) {}

	packedpair_t				m_pair;
	int							m_selfCollisions;
	ragdollcollisionrules_t		*m_pRules;
	IVPhysicsKeyHandler			*m_pHandler;
};

static void SolidMassCenterParsed( void *pData )
{
	solid_t *pSolid = (solid_t *)pData;
	pSolid->params.massCenterOverride = &pSolid->massCenterOverride;
}

static void SelfCollisionsParsed( void *pData )
{
	CPackedCollisionRulesHandler *pParsed = (CPackedCollisionRulesHandler *)pData;
	if ( pParsed->m_pRules )
	{
		pParsed->m_pRules->bSelfCollisions = pParsed->m_selfCollisions;
	}
}

static void CollisionPairParsed( void *pData )
{
	CPackedCollisionRulesHandler *pParsed = (CPackedCollisionRulesHandler *)pData;
	if ( pParsed->m_pRules && pParsed->m_pRules->bSelfCollisions )
	{
		pParsed->m_pRules->pCollisionSet->EnableCollisions( pParsed->m_pair.m_index0, pParsed->m_pair.m_index1 );
	}
}

#define PACKED_KEY( name, type, base, member )			{ name, offsetof( base, member ), type, 0, sizeof( ((base *)0)->member ), NULL }
#define PACKED_KEY_FN( name, type, base, member, fn )	{ name, offsetof( base, member ), type, 0, sizeof( ((base *)0)->member ), fn }

static packedkey_t s_solidKeys[] =
{
	PACKED_KEY( "index", PACKED_KEY_INT, solid_t, index ),
	PACKED_KEY( "contents", PACKED_KEY_INT, solid_t, contents ),
	PACKED_KEY( "name", PACKED_KEY_STRING, solid_t, name ),
	PACKED_KEY( "parent", PACKED_KEY_STRING, solid_t, parent ),
	PACKED_KEY( "mass", PACKED_KEY_FLOAT, solid_t, params.mass ),
	PACKED_KEY( "surfaceprop", PACKED_KEY_STRING, solid_t, surfaceprop ),
	PACKED_KEY_FN( "massCenterOverride", PACKED_KEY_VECTOR, solid_t, massCenterOverride, SolidMassCenterParsed ),
	PACKED_KEY( "damping", PACKED_KEY_FLOAT, solid_t, params.damping ),
	PACKED_KEY( "rotdamping", PACKED_KEY_FLOAT, solid_t, params.rotdamping ),
	PACKED_KEY( "drag", PACKED_KEY_FLOAT, solid_t, params.dragCoefficient ),
	{ "rollingdrag", 0, PACKED_KEY_FLOAT, PACKED_KEY_IGNORED, 0, NULL },
	PACKED_KEY( "inertia", PACKED_KEY_FLOAT, solid_t, params.inertia ),
	PACKED_KEY( "rotInertiaLimit", PACKED_KEY_FLOAT, solid_t, params.rotInertiaLimit ),
	PACKED_KEY( "volume", PACKED_KEY_FLOAT, solid_t, params.volume ),
};

static packedkey_t s_fluidKeys[] =
{
	PACKED_KEY( "index", PACKED_KEY_INT, fluid_t, index ),
	PACKED_KEY( "surfaceprop", PACKED_KEY_STRING, fluid_t, surfaceprop ),
	PACKED_KEY( "damping", PACKED_KEY_FLOAT, fluid_t, params.damping ),
	PACKED_KEY( "surfaceplane", PACKED_KEY_VECTOR4D, fluid_t, params.surfacePlane ),
	PACKED_KEY( "currentvelocity", PACKED_KEY_VECTOR, fluid_t, params.currentVelocity ),
	PACKED_KEY( "contents", PACKED_KEY_INT, fluid_t, params.contents ),
};

static packedkey_t s_ragdollConstraintKeys[] =
{
	PACKED_KEY( "parent", PACKED_KEY_INT, constraint_ragdollparams_t, parentIndex ),
	PACKED_KEY( "child", PACKED_KEY_INT, constraint_ragdollparams_t, childIndex ),
	PACKED_KEY( "xmin", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[0].minRotation ),
	PACKED_KEY( "xmax", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[0].maxRotation ),
	PACKED_KEY( "xfriction", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[0].torque ),
	PACKED_KEY( "ymin", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[1].minRotation ),
	PACKED_KEY( "ymax", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[1].maxRotation ),
	PACKED_KEY( "yfriction", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[1].torque ),
	PACKED_KEY( "zmin", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[2].minRotation ),
	PACKED_KEY( "zmax", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[2].maxRotation ),
	PACKED_KEY( "zfriction", PACKED_KEY_FLOAT, constraint_ragdollparams_t, axes[2].torque ),
};

static packedkey_t s_animatedFrictionKeys[] =
{
	PACKED_KEY( "animfrictionmin", PACKED_KEY_FLOAT, ragdollanimatedfriction_t, minFriction ),
	PACKED_KEY( "animfrictionmax", PACKED_KEY_FLOAT, ragdollanimatedfriction_t, maxFriction ),
	PACKED_KEY( "animfrictiontimein", PACKED_KEY_FLOAT, ragdollanimatedfriction_t, timeIn ),
	PACKED_KEY( "animfrictiontimeout", PACKED_KEY_FLOAT, ragdollanimatedfriction_t, timeOut ),
	PACKED_KEY( "animfrictiontimehold", PACKED_KEY_FLOAT, ragdollanimatedfriction_t, timeHold ),
};

static packedkey_t s_collisionRulesKeys[] =
{
	PACKED_KEY_FN( "selfcollisions", PACKED_KEY_INT, CPackedCollisionRulesHandler, m_selfCollisions, SelfCollisionsParsed ),
	PACKED_KEY_FN( "collisionpair", PACKED_KEY_INT_PAIR, CPackedCollisionRulesHandler, m_pair, CollisionPairParsed ),
};

static packedblock_t s_packedBlocks[] =
{
	{ "solid", s_solidKeys, ARRAYSIZE( s_solidKeys ) },
	{ "fluid", s_fluidKeys, ARRAYSIZE( s_fluidKeys ) },
	{ "ragdollconstraint", s_ragdollConstraintKeys, ARRAYSIZE( s_ragdollConstraintKeys ) },
	{ "animatedfriction", s_animatedFrictionKeys, ARRAYSIZE( s_animatedFrictionKeys ) },
	{ "collisionrules", s_collisionRulesKeys, ARRAYSIZE( s_collisionRulesKeys ) },
	{ "staticsolid", s_solidKeys, ARRAYSIZE( s_solidKeys ) },
};

class CVPhysicsParsePacked : public IVPhysicsKeyParser
{
public:
	CVPhysicsParsePacked( const packedvcollide_t *pPacked )
	{
		m_token = 0;
		m_pPacked = pPacked;
		m_pTokens = pPacked->Tokens();
		m_pStringOffsets = pPacked->StringOffsets();
		m_pStrings = pPacked->Strings();
		if ( pPacked->m_version != PACKED_VCOLLIDE_VERSION )
		{
			Error( "Bad packed vcollide!\n" );
		}
		NextBlock();
	}

	const char *GetCurrentBlockName( void ) { return GetTokenName( &m_pTokens[m_block] ); }
	bool		Finished( void ) { return m_token >= m_pPacked->m_tokenCount ? true : false; }
	void		ParseSolid( solid_t *pSolid, IVPhysicsKeyHandler *unknownKeyHandler )
	{
		if ( unknownKeyHandler )
		{
			unknownKeyHandler->SetDefaults( pSolid );
		}
		else
		{
			memset( pSolid, 0, sizeof( *pSolid ) );
		}
		pSolid->params.enableCollisions = false;
		ParseBlock( pSolid, s_solidKeys, ARRAYSIZE( s_solidKeys ), unknownKeyHandler );
	}
	void		ParseFluid( fluid_t *pFluid, IVPhysicsKeyHandler *unknownKeyHandler )
	{
		if ( unknownKeyHandler )
		{
			unknownKeyHandler->SetDefaults( pFluid );
		}
		else
		{
			memset( pFluid, 0, sizeof( *pFluid ) );
		}
		ParseBlock( pFluid, s_fluidKeys, ARRAYSIZE( s_fluidKeys ), unknownKeyHandler );
	}
	void		ParseRagdollConstraint( constraint_ragdollparams_t *pConstraint, IVPhysicsKeyHandler *unknownKeyHandler )
	{
		if ( unknownKeyHandler )
		{
			unknownKeyHandler->SetDefaults( pConstraint );
		}
		else
		{
			memset( pConstraint, 0, sizeof( *pConstraint ) );
			pConstraint->childIndex = -1;
			pConstraint->parentIndex = -1;
		}
		pConstraint->useClockwiseRotations = true;
		ParseBlock( pConstraint, s_ragdollConstraintKeys, ARRAYSIZE( s_ragdollConstraintKeys ), unknownKeyHandler );
	}
	void		ParseSurfaceTable( int *table, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseCustom( void *pCustom, IVPhysicsKeyHandler *unknownKeyHandler );
	void		ParseVehicle( vehicleparams_t *pVehicle, IVPhysicsKeyHandler *unknownKeyHandler ) {}
	void		SkipBlock( void ) { NextBlock(); }
	void		ParseCollisionRules( ragdollcollisionrules_t *pRules, IVPhysicsKeyHandler *unknownKeyHandler )
	{
		if ( unknownKeyHandler )
		{
			unknownKeyHandler->SetDefaults( pRules );
		}
		CPackedCollisionRulesHandler handler;
		handler.m_pHandler = unknownKeyHandler;
		handler.m_pRules = pRules;
		ParseBlock( &handler, s_collisionRulesKeys, ARRAYSIZE( s_collisionRulesKeys ), &handler );
	}
	void		ParseRagdollAnimatedFriction( ragdollanimatedfriction_t *pFriction, IVPhysicsKeyHandler *unknownKeyHandler )
	{
		if ( unknownKeyHandler )
		{
			unknownKeyHandler->SetDefaults( pFriction );
		}
		else
		{
			Q_memset( pFriction, 0, sizeof( *pFriction ) );
		}
		ParseBlock( pFriction, s_animatedFrictionKeys, ARRAYSIZE( s_animatedFrictionKeys ), unknownKeyHandler );
	}

private:
	const char *GetString( int index ) const { return m_pStrings + m_pStringOffsets[index]; }
	const char *GetTokenName( const packedtoken_t *pToken ) const
	{
		if ( pToken->m_block >= ARRAYSIZE( s_packedBlocks ) )
			return GetString( pToken->m_key );
		if ( pToken->m_type == PACKED_TOKEN_KEY )
			return s_packedBlocks[pToken->m_block].m_pKeys[pToken->m_key].m_pName;
		return s_packedBlocks[pToken->m_block].m_pName;
	}
	Vector4D	GetVector4D( const packedtoken_t *pToken ) const;
	void		NextBlock( void );
	void		ParseBlock( void *pData, const packedkey_t *pKeys, int keyCount, IVPhysicsKeyHandler *unknownKeyHandler );

	const packedvcollide_t	*m_pPacked;
	const packedtoken_t		*m_pTokens;
	const unsigned short	*m_pStringOffsets;
	const char				*m_pStrings;
	int						m_token;
	int						m_block;
};

Vector4D CVPhysicsParsePacked::GetVector4D( const packedtoken_t *pToken ) const
{
	return *(const Vector4D *)( m_pPacked->Values() + pToken->m_value );
}

void CVPhysicsParsePacked::NextBlock( void )
{
	while ( m_token < m_pPacked->m_tokenCount )
	{
		if ( m_pTokens[m_token].m_type == PACKED_TOKEN_BLOCK_START )
		{
			m_block = m_token;
			m_token++;
			return;
		}
		m_token++;
	}
}

void CVPhysicsParsePacked::ParseBlock( void *pData, const packedkey_t *pKeys, int keyCount, IVPhysicsKeyHandler *unknownKeyHandler )
{
	for ( int i = m_token; i < m_pPacked->m_tokenCount; i++ )
	{
		const packedtoken_t *pToken = &m_pTokens[i];
		if ( pToken->m_type == PACKED_TOKEN_KEY )
		{
			if ( pToken->m_block < ARRAYSIZE( s_packedBlocks ) )
			{
				const packedkey_t &key = s_packedBlocks[pToken->m_block].m_pKeys[pToken->m_key];
				if ( !( key.m_flags & ( PACKED_KEY_IGNORED | PACKED_KEY_AS_TEXT ) ) )
				{
					switch ( key.m_type )
					{
					case PACKED_KEY_INT:
						*(int *)( (char *)pData + key.m_offset ) = *(const int *)( m_pPacked->Values() + pToken->m_value );
						break;
					case PACKED_KEY_FLOAT:
						*(float *)( (char *)pData + key.m_offset ) = *(const float *)( m_pPacked->Values() + pToken->m_value );
						break;
					case PACKED_KEY_STRING:
						Q_strncpy( (char *)pData + key.m_offset, GetString( pToken->m_value ), key.m_size );
						break;
					case PACKED_KEY_VECTOR:
						{
							Vector value = *(const Vector *)( m_pPacked->Values() + pToken->m_value );
							*(Vector *)( (char *)pData + key.m_offset ) = value;
							break;
						}
					case PACKED_KEY_VECTOR4D:
						*(Vector4D *)( (char *)pData + key.m_offset ) = GetVector4D( pToken );
						break;
					case PACKED_KEY_INT_PAIR:
						{
							packedpair_t value = *(const packedpair_t *)( m_pPacked->Values() + pToken->m_value );
							*(packedpair_t *)( (char *)pData + key.m_offset ) = value;
							break;
						}
					}
					if ( key.m_pfnParsed )
					{
						key.m_pfnParsed( pData );
					}
					continue;
				}
			}
			const char *pName = GetTokenName( &m_pTokens[i] );
			if ( unknownKeyHandler )
			{
				unknownKeyHandler->ParseKeyValue( pData, pName, GetString( pToken->m_value ) );
			}
		}
		else if ( pToken->m_type == PACKED_TOKEN_BLOCK_END )
		{
			m_token = i + 1;
			NextBlock();
			return;
		}
	}
}

void CVPhysicsParsePacked::ParseSurfaceTable( int *table, IVPhysicsKeyHandler *unknownKeyHandler )
{
	for ( int i = m_token; i < m_pPacked->m_tokenCount; i++ )
	{
		const packedtoken_t *pToken = &m_pTokens[i];
		if ( pToken->m_type == PACKED_TOKEN_KEY )
		{
			int propIndex = physprops->GetSurfaceIndex( GetTokenName( &m_pTokens[i] ) );
			int tableIndex = atoi( GetString( m_pTokens[i].m_value ) );
			if ( tableIndex < 128 )
			{
				table[tableIndex] = propIndex;
			}
		}
		else if ( pToken->m_type == PACKED_TOKEN_BLOCK_END )
		{
			m_token = i + 1;
			NextBlock();
			return;
		}
	}
}

static const char *FormatPackedValue( const packedvcollide_t *pPacked, const packedtoken_t *pToken, int type, char *pOut, int outSize )
{
	switch ( type )
	{
	case PACKED_KEY_INT:
		Q_snprintf( pOut, outSize, "%d", *(const int *)( pPacked->Values() + pToken->m_value ) );
		return pOut;
	case PACKED_KEY_FLOAT:
		Q_snprintf( pOut, outSize, "%f", *(const float *)( pPacked->Values() + pToken->m_value ) );
		return pOut;
	case PACKED_KEY_INT_PAIR:
		{
			packedpair_t value = *(const packedpair_t *)( pPacked->Values() + pToken->m_value );
			Q_snprintf( pOut, outSize, "%d,%d", value.m_index0, value.m_index1 );
			return pOut;
		}
	case PACKED_KEY_VECTOR:
		{
			Vector value = *(const Vector *)( pPacked->Values() + pToken->m_value );
			Q_snprintf( pOut, outSize, "%f %f %f ", value.x, value.y, value.z );
			return pOut;
		}
	case PACKED_KEY_VECTOR4D:
		{
			Vector4D value = *(const Vector4D *)( pPacked->Values() + pToken->m_value );
			Q_snprintf( pOut, outSize, "%f %f %f %f ", value.x, value.y, value.z, value.w );
			return pOut;
		}
	default:
		return pPacked->Strings() + pPacked->StringOffsets()[pToken->m_value];
	}
}

void CVPhysicsParsePacked::ParseCustom( void *pCustom, IVPhysicsKeyHandler *unknownKeyHandler )
{
	if ( unknownKeyHandler )
	{
		unknownKeyHandler->SetDefaults( pCustom );
	}

	int depth = 0;
	for ( int i = m_token; i < m_pPacked->m_tokenCount; i++ )
	{
		const packedtoken_t *pToken = &m_pTokens[i];
		if ( pToken->m_type == PACKED_TOKEN_KEY )
		{
			if ( unknownKeyHandler )
			{
				char text[512];
				const char *pValue = NULL;
				if ( m_pTokens[i].m_block < ARRAYSIZE( s_packedBlocks ) )
				{
					const packedkey_t &key = s_packedBlocks[pToken->m_block].m_pKeys[pToken->m_key];
					if ( !( key.m_flags & ( PACKED_KEY_IGNORED | PACKED_KEY_AS_TEXT ) ) )
					{
						pValue = FormatPackedValue( m_pPacked, pToken, key.m_type, text, sizeof( text ) );
					}
				}
				if ( !pValue )
				{
					pValue = GetString( m_pTokens[i].m_value );
				}
				unknownKeyHandler->ParseKeyValue( pCustom, GetTokenName( &m_pTokens[i] ), pValue );
			}
		}
		else if ( pToken->m_type == PACKED_TOKEN_BLOCK_START )
		{
			depth++;
			if ( unknownKeyHandler )
			{
				unknownKeyHandler->ParseKeyValue( pCustom, GetTokenName( &m_pTokens[i] ), "{" );
			}
		}
		else if ( pToken->m_type == PACKED_TOKEN_BLOCK_END )
		{
			depth--;
			if ( depth < 0 )
			{
				m_token = i + 1;
				NextBlock();
				return;
			}
		}
	}
	m_token = m_pPacked->m_tokenCount;
}

class CPackedStringTable
{
public:
	int AddString( const char *pString );
	const char *GetString( int index ) { return &m_text[m_offsets[index]]; }

	CUtlVector<unsigned short>	m_offsets;
	CUtlVector<char>			m_text;
};

int CPackedStringTable::AddString( const char *pString )
{
	for ( int i = 0; i < m_offsets.Count(); i++ )
	{
		if ( !Q_stricmp( GetString( i ), pString ) )
			return i;
	}

	int len = Q_strlen( pString ) + 1;
	int offset = m_text.Count();
	m_offsets.AddToTail( offset );
	m_text.AddMultipleToTail( len );
	char *pOut = &m_text[offset];
	for ( int i = 0; i < len; i++ )
	{
		*pOut++ = tolower( pString[i] );
	}
	return m_offsets.Count() - 1;
}

static int PackValue( const packedkey_t &key, const char *pText, int *pOut )
{
	if ( key.m_flags & ( PACKED_KEY_IGNORED | PACKED_KEY_AS_TEXT ) )
		return 0;

	switch ( key.m_type )
	{
	case PACKED_KEY_INT:
		*pOut = atoi( pText );
		return 1;
	case PACKED_KEY_FLOAT:
		*(float *)pOut = atof( pText );
		return 1;
	case PACKED_KEY_INT_PAIR:
		{
			char token[256];
			packedpair_t *pPair = (packedpair_t *)pOut;
			const char *pStr = nexttoken( token, sizeof( token ), pText, ',' );
			int index0 = atoi( token );
			nexttoken( token, sizeof( token ), pStr, ',' );
			int index1 = atoi( token );
			pPair->m_index0 = index0;
			pPair->m_index1 = index1;
			return 1;
		}
	case PACKED_KEY_VECTOR:
		{
			Vector value;
			ReadVector( pText, value );
			*(Vector *)pOut = value;
			return 3;
		}
	case PACKED_KEY_VECTOR4D:
		{
			Vector4D value;
			ReadVector4D( pText, value );
			*(Vector4D *)pOut = value;
			return 4;
		}
	default:
		return 0;
	}
}

#define INVALID_PACKED_BLOCK 0xFFFF

static unsigned short FindPackedBlock( const char *pName )
{
	for ( int i = 0; i < ARRAYSIZE( s_packedBlocks ); i++ )
	{
		if ( !Q_stricmp( pName, s_packedBlocks[i].m_pName ) )
			return i;
	}
	return INVALID_PACKED_BLOCK;
}

char *PackVCollideText( const char *pText, int textSize, int *pSizeOut )
{
	const char *pBuffer = pText;
	char key[MAX_KEYVALUE], value[MAX_KEYVALUE];
	key[0] = 0;
	int depth = 0;
	CUtlVector<packedtoken_t> tokens;
	CPackedStringTable strings;
	CUtlVector<int> values;
	int blocks[16];
	blocks[0] = INVALID_PACKED_BLOCK;

	while ( pBuffer )
	{
		packedtoken_t token;
		pBuffer = ParseKeyvalue( pBuffer, key, value );
		if ( key[0] == '}' )
		{
			token.m_type = PACKED_TOKEN_BLOCK_END;
			token.m_block = blocks[depth];
			token.m_key = 0;
			token.m_value = 0;
			tokens.AddToTail( token );
			depth--;
			if ( depth < 0 )
				break;
		}
		else if ( value[0] == '{' )
		{
			depth++;
			token.m_type = PACKED_TOKEN_BLOCK_START;
			blocks[depth] = FindPackedBlock( key );
			token.m_block = blocks[depth];
			token.m_key = 0;
			token.m_value = 0;
			if ( token.m_block == INVALID_PACKED_BLOCK )
			{
				token.m_key = strings.AddString( key );
			}
			tokens.AddToTail( token );
		}
		else if ( key[0] )
		{
			token.m_type = PACKED_TOKEN_KEY;
			token.m_block = INVALID_PACKED_BLOCK;
			int block = blocks[depth];
			if ( block < ARRAYSIZE( s_packedBlocks ) )
			{
				for ( int i = 0; i < s_packedBlocks[block].m_keyCount; i++ )
				{
					if ( !Q_stricmp( key, s_packedBlocks[block].m_pKeys[i].m_pName ) )
					{
						token.m_block = block;
						token.m_key = i;
						int data[4];
						int count = PackValue( s_packedBlocks[block].m_pKeys[i], value, data );
						if ( count > 0 )
						{
							int index = -1;
							if ( count == 1 )
							{
								index = values.Find( data[0] );
							}
							if ( index < 0 )
							{
								index = values.AddToTail( data[0] );
								for ( int j = 1; j < count; j++ )
								{
									values.AddToTail( data[j] );
								}
							}
							token.m_value = index * sizeof( int );
						}
						else
						{
							token.m_value = strings.AddString( value );
						}
						break;
					}
				}
			}
			if ( token.m_block == INVALID_PACKED_BLOCK )
			{
				token.m_key = strings.AddString( key );
				token.m_value = strings.AddString( value );
			}
			tokens.AddToTail( token );
		}
	}

	int stringCount = strings.m_offsets.Count();
	int valueOffset = AlignValue( sizeof( packedvcollide_t ) + tokens.Count() * sizeof( packedtoken_t ) + stringCount * sizeof( unsigned short ) + strings.m_text.Count(), 4 );
	unsigned short valueSize = values.Count() * sizeof( int );
	int size = valueOffset + valueSize;
	char *pOut = new char[size];
	packedvcollide_t *pPacked = (packedvcollide_t *)pOut;
	pPacked->m_tokenCount = tokens.Count();
	pPacked->m_version = PACKED_VCOLLIDE_VERSION;
	memcpy( (void *)pPacked->Tokens(), tokens.Base(), tokens.Count() * sizeof( packedtoken_t ) );
	pPacked->m_stringCount = stringCount;
	memcpy( (void *)pPacked->StringOffsets(), strings.m_offsets.Base(), stringCount * sizeof( unsigned short ) );
	memcpy( (void *)pPacked->Strings(), strings.m_text.Base(), strings.m_text.Count() );
	pPacked->m_valueSize = valueSize;
	pPacked->m_valueOffset = valueOffset;
	memcpy( (void *)pPacked->Values(), values.Base(), valueSize );
	*pSizeOut = size;
	return pOut;
}

IVPhysicsKeyParser *CreateVPhysicsKeyParser( const char *pKeyData, bool bIsPacked )
{
	if ( bIsPacked )
		return new CVPhysicsParsePacked( (const packedvcollide_t *)pKeyData );

	return new CVPhysicsParse( pKeyData );
}

void DestroyVPhysicsKeyParser( IVPhysicsKeyParser *pParser )
{
	delete pParser;
}

//-----------------------------------------------------------------------------
// Helper functions for parsing script file
//-----------------------------------------------------------------------------

const char *ParseKeyvalue( const char *pBuffer, char (&key)[MAX_KEYVALUE], char (&value)[MAX_KEYVALUE] )
{
	char token[MAX_KEYVALUE];
	pBuffer = ParseFile( pBuffer, token, sizeof( token ), NULL, NULL );
	if ( Q_strlen( token ) < MAX_KEYVALUE )
	{
		Q_strncpy( key, token, MAX_KEYVALUE );
		Q_strlower( key );
	}

	// no value on a close brace
	if ( !Q_strcmp( key, "}" ) )
	{
		value[0] = 0;
		return pBuffer;
	}

	pBuffer = ParseFile( pBuffer, token, sizeof( token ), NULL, NULL );
	if ( Q_strlen( token ) < MAX_KEYVALUE )
	{
		Q_strncpy( value, token, MAX_KEYVALUE );
		Q_strlower( value );
	}

	return pBuffer;
}
