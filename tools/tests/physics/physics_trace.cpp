// Plays fixed scenes in a vphysics library through its public interface and prints what happens.
// Usage: physics_trace path/to/vphysics [scene...]
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#undef CreateEvent
#undef GetObject
#else
#include <dlfcn.h>
#include <unistd.h>
#endif
#include "tier0/dbg.h"
#include "mathlib/mathlib.h"
#include "mathlib/polyhedron.h"
#include "vphysics_interface.h"
#include "vphysics/collision_set.h"
#include "vphysics/constraints.h"
#include "vphysics/friction.h"
#include "vphysics/performance.h"
#include "vphysics/player_controller.h"
#include "vphysics/virtualmesh.h"
#include "vcollide.h"
#include "vcollide_parse.h"
#include "cmodel.h"
#include "gametrace.h"

static IPhysics *physics;
static IPhysicsCollision *collision;
static IPhysicsSurfaceProps *props;
static const char *scene;

static const float TICK = 1.0f / 60.0f;

static void print( const char *label, const float *values, int count )
{
	printf( "%s %s", scene, label );
	for ( int i = 0; i < count; i++ )
		printf( " %.9g", values[i] );
	printf( "\n" );
}

static void print( const char *label, float value ) { print( label, &value, 1 ); }
static void print( const char *label, const Vector &value ) { print( label, value.Base(), 3 ); }

static objectparams_t object_params( float mass )
{
	objectparams_t p;
	memset( &p, 0, sizeof( p ) );
	p.mass = mass;
	p.inertia = 1.0f;
	p.damping = 0.1f;
	p.rotdamping = 0.1f;
	p.rotInertiaLimit = 0.05f;
	p.pName = "test";
	p.dragCoefficient = 1.0f;
	p.enableCollisions = true;
	return p;
}

class Events : public IPhysicsCollisionSolver, public IPhysicsCollisionEvent, public IPhysicsObjectEvent,
	public IPhysicsConstraintEvent
{
public:
	Events() { memset( counts, 0, sizeof( counts ) ); impact = 0; scrape = 0; blocked[0] = blocked[1] = NULL; }

	int ShouldCollide( IPhysicsObject *a, IPhysicsObject *b, void *, void * )
	{
		return !( ( a == blocked[0] && b == blocked[1] ) || ( a == blocked[1] && b == blocked[0] ) );
	}
	int ShouldSolvePenetration( IPhysicsObject *, IPhysicsObject *, void *, void *, float ) { return 1; }
	bool ShouldFreezeObject( IPhysicsObject * ) { return true; }
	int AdditionalCollisionChecksThisTick( int done ) { return done < 1200 ? 1200 - done : 0; }
	bool ShouldFreezeContacts( IPhysicsObject **, int ) { return true; }

	void PreCollision( vcollisionevent_t * ) {}
	void PostCollision( vcollisionevent_t *e ) { counts[0]++; impact += e->collisionSpeed; }
	void Friction( IPhysicsObject *, float energy, int, int, IPhysicsCollisionData * ) { counts[1]++; scrape += energy; }
	void StartTouch( IPhysicsObject *, IPhysicsObject *, IPhysicsCollisionData * ) { counts[2]++; }
	void EndTouch( IPhysicsObject *, IPhysicsObject *, IPhysicsCollisionData * ) { counts[3]++; }
	void FluidStartTouch( IPhysicsObject *, IPhysicsFluidController * ) { counts[4]++; }
	void FluidEndTouch( IPhysicsObject *, IPhysicsFluidController * ) { counts[5]++; }
	void PostSimulationFrame() {}
	void ObjectEnterTrigger( IPhysicsObject *, IPhysicsObject * ) { counts[6]++; }
	void ObjectLeaveTrigger( IPhysicsObject *, IPhysicsObject * ) { counts[7]++; }
	void ObjectWake( IPhysicsObject * ) { counts[8]++; }
	void ObjectSleep( IPhysicsObject * ) { counts[9]++; }
	void ConstraintBroken( IPhysicsConstraint * ) { counts[10]++; }

	int counts[11];
	float impact, scrape;
	IPhysicsObject *blocked[2];
};

// the same settings as CPhysicsHook::LevelInitPreEntity
class World
{
public:
	World()
	{
		env = physics->CreateEnvironment();
		physics_performanceparams_t perf;
		perf.Defaults();
		perf.maxCollisionsPerObjectPerTimestep = 10;
		env->SetPerformanceSettings( &perf );
		env->EnableDeleteQueue( true );
		env->SetCollisionSolver( &events );
		env->SetCollisionEventHandler( &events );
		env->SetConstraintEventHandler( &events );
		env->EnableConstraintNotify( true );
		env->SetObjectEventHandler( &events );
		env->SetSimulationTimestep( TICK );
		// all environments share one random number generator, and this seeds it
		env->ResetSimulationClock();
		env->SetGravity( Vector( 0, 0, -600 ) );
		env->SetAirDensity( 2.0f );
		count = tick = 0;
		every = 6;
	}
	~World()
	{
		float counts[13];
		for ( int i = 0; i < 11; i++ )
			counts[i] = (float)events.counts[i];
		counts[11] = events.impact;
		counts[12] = events.scrape;
		print( "events", counts, 13 );
		env->EnableConstraintNotify( false );
		env->SetQuickDelete( true );
		physics->DestroyEnvironment( env );
	}

	IPhysicsObject *still( const Vector &mins, const Vector &maxs, const char *material = "default",
		const QAngle &angles = vec3_angle, const Vector &at = vec3_origin )
	{
		objectparams_t p = object_params( 1 );
		return env->CreatePolyObjectStatic( collision->BBoxToCollide( mins, maxs ), props->GetSurfaceIndex( material ),
			at, angles, &p );
	}
	IPhysicsObject *floor( const char *material = "default" )
	{
		return still( Vector( -2000, -2000, -64 ), Vector( 2000, 2000, 0 ), material );
	}
	IPhysicsObject *solid( const char *name, CPhysCollide *shape, float mass, const Vector &at,
		const QAngle &angles = vec3_angle, const char *material = "metal" )
	{
		objectparams_t p = object_params( mass );
		p.volume = collision->CollideVolume( shape );
		return watch( name, env->CreatePolyObject( shape, props->GetSurfaceIndex( material ), at, angles, &p ) );
	}
	IPhysicsObject *box( const char *name, float half, float mass, const Vector &at,
		const QAngle &angles = vec3_angle, const char *material = "metal" )
	{
		return solid( name, collision->BBoxToCollide( Vector( -half, -half, -half ), Vector( half, half, half ) ),
			mass, at, angles, material );
	}
	IPhysicsObject *ball( const char *name, float radius, float mass, const Vector &at, const char *material = "metal" )
	{
		objectparams_t p = object_params( mass );
		return watch( name, env->CreateSphereObject( radius, props->GetSurfaceIndex( material ), at, vec3_angle, &p, false ) );
	}
	IPhysicsObject *watch( const char *name, IPhysicsObject *object )
	{
		names[count] = name;
		objects[count++] = object;
		object->SetCallbackFlags( object->GetCallbackFlags() | CALLBACK_GLOBAL_COLLIDE_STATIC | CALLBACK_GLOBAL_TOUCH_STATIC );
		object->Wake();
		return object;
	}

	void report()
	{
		for ( int i = 0; i < count; i++ )
		{
			matrix3x4_t m;
			Vector v;
			AngularImpulse w;
			objects[i]->GetPositionMatrix( &m );
			objects[i]->GetVelocity( &v, &w );
			float out[16] = { m[0][3], m[1][3], m[2][3], m[0][0], m[1][0], m[2][0], m[0][1], m[1][1], m[2][1],
				v.x, v.y, v.z, w.x, w.y, w.z, objects[i]->IsAsleep() ? 1.0f : 0.0f };
			char label[64];
			sprintf( label, "at %d %s", tick, names[i] );
			print( label, out, 16 );
		}
	}
	void step()
	{
		env->Simulate( TICK );
		if ( ++tick % every == 0 )
			report();
	}
	void run( float seconds )
	{
		for ( int i = (int)( seconds / TICK + 0.5f ); i > 0; i-- )
			step();
	}

	IPhysicsEnvironment *env;
	Events events;
	const char *names[32];
	IPhysicsObject *objects[32];
	int count, tick, every;
};

static void drop()
{
	World w;
	w.floor();
	w.box( "flat", 20, 40, Vector( -300, 0, 220 ) );
	w.box( "tilted", 20, 40, Vector( 0, 0, 220 ), QAngle( 12, 25, 7 ) );
	w.box( "corner", 20, 40, Vector( 300, 0, 220 ), QAngle( 45, 0, 35 ) );
	w.box( "rubber", 20, 40, Vector( 600, 0, 220 ), QAngle( 12, 25, 7 ), "rubber" );
	w.ball( "ball", 20, 40, Vector( 900, 0, 220 ) );
	w.run( 6 );
}

static void spin()
{
	World w;
	w.floor();
	AngularImpulse turn( 400, -900, 1500 );
	Vector push( 300, 80, 200 );
	w.box( "box", 20, 40, Vector( 0, 0, 100 ) )->SetVelocity( &push, &turn );
	CPhysConvex *plank = collision->BBoxToConvex( Vector( -60, -10, -4 ), Vector( 60, 10, 4 ) );
	w.solid( "plank", collision->ConvertConvexToCollide( &plank, 1 ), 25, Vector( 0, 400, 100 ) )->SetVelocity( &push, &turn );
	AngularImpulse fast( 0, 0, 9000 );
	Vector rush( 5000, 0, 0 );
	w.box( "fast", 20, 40, Vector( -1500, -400, 600 ) )->SetVelocity( &rush, &fast );
	w.run( 6 );
}

static void stack()
{
	World w;
	w.floor();
	static const char *names[] = { "one", "two", "three", "four", "five" };
	for ( int i = 0; i < 5; i++ )
		w.box( names[i], 20, 40, Vector( i * 1.5f, i * -1.0f, 21.0f + i * 41 ) );
	w.run( 6 );
}

static void pile()
{
	World w;
	w.floor();
	static const char *names[] = { "a", "b", "c", "d", "e", "f", "g", "h" };
	for ( int i = 0; i < 8; i++ )
		w.box( names[i], 20, 40, Vector( ( i % 3 ) * 9.0f - 8, ( i % 2 ) * 11.0f - 5, 40.0f + i * 60 ), QAngle( i * 17, i * 31, i * 23 ) );
	w.run( 8 );
}

static void slide()
{
	static const char *materials[] = { "default", "metal", "ice", "gel" };
	for ( int i = 0; i < 4; i++ )
	{
		World w;
		w.floor( materials[i] );
		w.still( Vector( -200, -100, -4 ), Vector( 200, 100, 4 ), materials[i], QAngle( 25, 0, 0 ), Vector( 0, 600, 100 ) );
		Vector push( 500, 0, 0 );
		w.box( materials[i], 20, 40, Vector( -800, 0, 20.2f ) )->SetVelocity( &push, NULL );
		w.box( "ramp", 20, 40, Vector( -100, 600, 175 ), QAngle( 25, 0, 0 ) );
		w.ball( "ball", 20, 40, Vector( -100, 560, 190 ) );
		w.run( 5 );
	}
}

// CGrabController::Simulate and PhysComputeSlideDirection
class Grab : public IMotionEvent
{
public:
	Grab( World &world, IPhysicsObject *held ) : w( world ), object( held )
	{
		memset( &shadow, 0, sizeof( shadow ) );
		shadow.maxSpeed = 1000;
		shadow.maxAngular = shadow.maxDampAngular = 360 * 10;
		shadow.maxDampSpeed = 2000;
		shadow.dampFactor = 1;
		object->GetPosition( &shadow.targetPosition, &shadow.targetRotation );
		float damping = 10;
		object->SetDamping( NULL, &damping );
		object->SetMass( 1 );
		object->EnableDrag( false );
		controller = w.env->CreateMotionController( this );
		controller->AttachObject( object, true );
		controller->SetPriority( IPhysicsMotionController::HIGH_PRIORITY );
	}
	~Grab() { w.env->DestroyMotionController( controller ); }

	simresult_e Simulate( IPhysicsMotionController *, IPhysicsObject *held, float dt, Vector &linear, AngularImpulse &angular )
	{
		arrive = held->ComputeShadowControl( shadow, arrive, dt );
		Vector velocity;
		held->GetVelocity( &velocity, NULL );
		IPhysicsFrictionSnapshot *contacts = held->CreateFrictionSnapshot();
		for ( ; contacts->IsValid(); contacts->NextFrictionData() )
		{
			IPhysicsObject *other = contacts->GetObject( 1 );
			if ( other->IsMoveable() && other->GetMass() <= 128 )
				continue;
			Vector normal;
			contacts->GetSurfaceNormal( normal );
			float into = DotProduct( velocity, normal );
			if ( into > 0 )
				velocity -= normal * into;
		}
		held->DestroyFrictionSnapshot( contacts );
		held->SetVelocityInstantaneous( &velocity, NULL );
		linear.Init();
		angular.Init();
		return SIM_LOCAL_ACCELERATION;
	}
	void move( const Vector &to, const QAngle &angles )
	{
		shadow.targetPosition = to;
		shadow.targetRotation = angles;
		arrive = TICK;
		object->Wake();
	}

	World &w;
	IPhysicsObject *object;
	IPhysicsMotionController *controller;
	hlshadowcontrol_params_t shadow;
	float arrive;
};

static void carry()
{
	World w;
	w.floor();
	w.still( Vector( 200, -400, 0 ), Vector( 216, 400, 200 ) );
	w.box( "bumped", 20, 40, Vector( 60, 90, 21 ) );
	IPhysicsObject *cube = w.box( "held", 20, 40, Vector( 0, 0, 40 ) );
	Grab grab( w, cube );
	for ( int i = 0; i < 300; i++ )
	{
		// swing around, press into the wall and the loose box, then hold still
		float t = MIN( i, 220 ) * TICK;
		grab.move( Vector( 120 * sinf( t * 2 ) + 90, 140 * sinf( t * 1.3f ), 50 + 25 * sinf( t * 3 ) ), QAngle( 0, t * 90, 0 ) );
		w.step();
	}
	grab.controller->DetachObject( cube );
	cube->SetMass( 40 );
	w.run( 2 );
}

class Pusher : public IMotionEvent
{
public:
	simresult_e Simulate( IPhysicsMotionController *, IPhysicsObject *object, float, Vector &linear, AngularImpulse &angular )
	{
		Vector at;
		object->GetPosition( &at, NULL );
		linear = kind == SIM_GLOBAL_FORCE || kind == SIM_LOCAL_FORCE ? Vector( 9000, 0, 30000 ) : Vector( 250, 0, 620 );
		if ( at.z > 200 )
			linear.z *= 0.8f;
		angular.Init( 20, 60, -30 );
		return kind;
	}
	simresult_e kind;
};

// what a funnel and other motion controllers do
static void controllers()
{
	for ( int kind = IMotionEvent::SIM_NOTHING; kind <= IMotionEvent::SIM_GLOBAL_FORCE; kind++ )
	{
		World w;
		w.floor();
		Pusher pusher;
		pusher.kind = (IMotionEvent::simresult_e)kind;
		IPhysicsMotionController *controller = w.env->CreateMotionController( &pusher );
		controller->AttachObject( w.box( "pushed", 20, 40, Vector( 0, 0, 60 ), QAngle( 10, 20, 30 ) ), true );
		w.run( 3 );
		w.env->DestroyMotionController( controller );
	}
}

// lifts, doors and trains move this way
static void lift()
{
	World w;
	w.floor();
	IPhysicsObject *plate = w.solid( "plate", collision->BBoxToCollide( Vector( -60, -60, -4 ), Vector( 60, 60, 4 ) ), 1000, Vector( 0, 0, 10 ) );
	plate->SetShadow( 10000, 10000, false, false );
	plate->SetShadow( 10000, 10000, false, false );
	w.box( "rider", 20, 40, Vector( 5, 3, 35 ) );
	w.box( "edge", 20, 40, Vector( 58, -40, 35 ), QAngle( 0, 30, 0 ) );
	for ( int i = 0; i < 360; i++ )
	{
		float t = i * TICK;
		plate->UpdateShadow( Vector( t > 2 ? 60 * sinf( ( t - 2 ) * 2 ) : 0, 0, 10 + 80 * MIN( t, 2 ) ), QAngle( 0, t > 4 ? ( t - 4 ) * 45 : 0, 0 ), false, TICK );
		w.step();
	}
}

static void player()
{
	World w;
	w.floor();
	objectparams_t p = object_params( 85 );
	p.rotInertiaLimit = 1e24f;
	p.inertia = 1e24f;
	p.dragCoefficient = 0;
	p.damping = p.rotdamping = 0;
	IPhysicsObject *body = w.watch( "player", w.env->CreatePolyObject( collision->BBoxToCollide( Vector( -16, -16, 0 ), Vector( 16, 16, 72 ) ),
		props->GetSurfaceIndex( "player" ), Vector( 0, 0, 0.5f ), vec3_angle, &p ) );
	w.box( "pushed", 20, 40, Vector( 90, 5, 20.5f ) );
	w.box( "heavy", 30, 900, Vector( 0, 220, 30.5f ) );
	w.box( "falling", 20, 40, Vector( 150, -160, 500 ) );
	body->SetCallbackFlags( body->GetCallbackFlags() | CALLBACK_IS_PLAYER_CONTROLLER );
	IPhysicsPlayerController *controller = w.env->CreatePlayerController( body );
	controller->SetPushMassLimit( 350 );
	controller->SetPushSpeedLimit( 50 );
	Vector at( 0, 0, 0.5f );
	for ( int i = 0; i < 360; i++ )
	{
		Vector velocity = i < 90 ? Vector( 175, 0, 0 ) : i < 150 ? Vector( -175, 0, 0 ) : i < 270 ? Vector( 0, 150, 0 ) : vec3_origin;
		at += velocity * TICK;
		controller->MaxSpeed( velocity );
		controller->Update( at, velocity, TICK, true, NULL );
		w.step();
		if ( w.tick % 6 == 0 )
		{
			Vector impulse, shadow, speed;
			controller->GetLastImpulse( &impulse );
			controller->GetShadowPosition( &shadow, NULL );
			controller->GetShadowVelocity( &speed );
			float out[8] = { shadow.x, shadow.y, shadow.z, speed.x, speed.y, speed.z,
				controller->IsInContact() ? 1.0f : 0.0f, (float)controller->GetContactState( 1 ) };
			char label[32];
			sprintf( label, "controller %d", w.tick );
			print( label, out, 8 );
		}
	}
	w.env->DestroyPlayerController( controller );
}

// a light bridge or a clip brush goes away, and one appears inside a box
static void bridge()
{
	World w;
	w.floor();
	IPhysicsObject *shelf = w.still( Vector( -80, -40, 96 ), Vector( 80, 40, 100 ) );
	IPhysicsObject *clip = w.still( Vector( 200, -40, 96 ), Vector( 360, 40, 100 ) );
	IPhysicsObject *filtered = w.still( Vector( 500, -40, 96 ), Vector( 660, 40, 100 ) );
	w.box( "on_shelf", 20, 40, Vector( 0, 0, 121 ) );
	w.box( "on_clip", 20, 40, Vector( 280, 0, 121 ) );
	IPhysicsObject *box = w.box( "on_filtered", 20, 40, Vector( 580, 0, 121 ) );
	IPhysicsObject *floor_box = w.box( "inside", 20, 40, Vector( 900, 0, 21 ) );
	w.run( 3 );
	w.env->DestroyObject( shelf );
	clip->EnableCollisions( false );
	w.events.blocked[0] = box;
	w.events.blocked[1] = filtered;
	box->RecheckCollisionFilter();
	box->RecheckContactPoints();
	w.still( Vector( 860, -40, 30 ), Vector( 1000, 40, 34 ) )->RecheckContactPoints( true );
	w.run( 3 );
	print( "inside_awake", floor_box->IsAsleep() ? 0.0f : 1.0f );
	clip->EnableCollisions( true );
	w.run( 1 );
}

// boxes start overlapping each other and the floor
static void penetrate()
{
	World w;
	w.floor();
	w.box( "sunk", 20, 40, Vector( -300, 0, 10 ), QAngle( 0, 10, 0 ) );
	w.box( "under", 20, 40, Vector( 0, 0, 20.5f ) );
	w.box( "over", 20, 40, Vector( 6, 4, 38 ), QAngle( 5, 20, 0 ) );
	w.box( "same_a", 20, 40, Vector( 300, 0, 60 ) );
	w.box( "same_b", 20, 40, Vector( 300, 0, 60 ) );
	w.run( 5 );
}

static void leave_portal( IPhysicsObject *object )
{
	Vector at, velocity;
	AngularImpulse turn;
	object->GetPosition( &at, NULL );
	object->GetVelocity( &velocity, &turn );
	Vector out( 500 - at.z, at.y, 100 + at.x );
	Vector fling( -velocity.z, velocity.y, velocity.x );
	object->SetPosition( out, QAngle( 90, 0, 0 ), true );
	object->SetVelocityInstantaneous( &fling, NULL );
}

// a box falls into a hole made of a triangle mesh, is copied to a second world, and is flung out
static void portal()
{
	World w;
	static const float edge[5][2] = { { -32, -54 }, { 32, -54 }, { 32, 54 }, { -32, 54 }, { -32, -54 } };
	CPhysPolysoup *soup = collision->PolysoupCreate();
	for ( int i = 0; i < 4; i++ )
	{
		Vector a( edge[i][0], edge[i][1], 0 ), b( edge[i + 1][0], edge[i + 1][1], 0 ), c( b.x * 20, b.y * 20, 0 ), d( a.x * 20, a.y * 20, 0 );
		Vector down( 0, 0, -60 );
		collision->PolysoupAddTriangle( soup, a, b, c, 0 );
		collision->PolysoupAddTriangle( soup, a, c, d, 0 );
		collision->PolysoupAddTriangle( soup, b, a, a + down, 0 );
		collision->PolysoupAddTriangle( soup, b, a + down, b + down, 0 );
	}
	objectparams_t p = object_params( 1 );
	w.env->CreatePolyObjectStatic( collision->ConvertPolysoupToCollide( soup, false ), props->GetSurfaceIndex( "default" ), vec3_origin, vec3_angle, &p );
	collision->PolysoupDestroy( soup );
	w.still( Vector( 400, -300, 0 ), Vector( 1200, 300, 8 ) );
	IPhysicsObject *box = w.box( "falls_in", 20, 40, Vector( 3, 10, 300 ), QAngle( 3, 8, 2 ) );
	w.box( "misses", 20, 40, Vector( 200, 200, 300 ), QAngle( 3, 8, 2 ) );
	w.box( "on_rim", 20, 40, Vector( 40, -60, 100 ) );

	World copy;
	IPhysicsObject *clone = copy.box( "clone", 20, 40, Vector( 0, 0, 0 ) );
	bool flung = false;
	for ( int i = 0; i < 300; i++ )
	{
		w.step();
		clone->SyncWith( box );
		if ( i % 6 == 0 )
			copy.report();
		Vector at;
		box->GetPosition( &at, NULL );
		if ( !flung && at.z < -20 )
		{
			leave_portal( box );
			flung = true;
		}
	}
}

static IPhysicsConstraintGroup *group( World &w )
{
	constraint_groupparams_t p;
	p.Defaults();
	return w.env->CreateConstraintGroup( p );
}

static void ragdoll()
{
	World w;
	w.floor();
	// three free axes, two and one take different paths when the joint is built
	for ( int free_axes = 1; free_axes <= 3; free_axes++ )
	{
		static const char *names[3][4] = { { "a0", "a1", "a2", "a3" }, { "b0", "b1", "b2", "b3" }, { "c0", "c1", "c2", "c3" } };
		IPhysicsConstraintGroup *joints = group( w );
		IPhysicsObject *last = NULL;
		for ( int i = 0; i < 4; i++ )
		{
			IPhysicsObject *bone = w.solid( names[free_axes - 1][i], collision->BBoxToCollide( Vector( -12, -5, -4 ), Vector( 12, 5, 4 ) ), 10 - i * 2,
				Vector( i * 26.0f, free_axes * 200.0f, 150 ), vec3_angle, "flesh" );
			if ( last )
			{
				constraint_ragdollparams_t p;
				p.Defaults();
				p.constraintToReference[0][3] = 13;
				p.constraintToAttached[0][3] = -13;
				for ( int axis = 0; axis < free_axes; axis++ )
					p.axes[axis].SetAxisFriction( -30.0f - axis * 10, 45.0f + axis * 5, 2 );
				w.env->CreateRagdollConstraint( last, bone, joints, p );
			}
			last = bone;
		}
		joints->Activate();
	}
	w.run( 6 );
}

static void joints()
{
	World w;
	w.floor();
	IPhysicsObject *post = w.still( Vector( -10, -900, 290 ), Vector( 10, 900, 310 ) );

	constraint_hingeparams_t hinge;
	hinge.Defaults();
	hinge.worldPosition.Init( 0, -800, 280 );
	hinge.worldAxisDirection.Init( 0, 1, 0 );
	hinge.hingeAxis.SetAxisFriction( -60, 80, 5 );
	w.env->CreateHingeConstraint( post, w.box( "hinge", 20, 40, Vector( 60, -800, 280 ) ), NULL, hinge );

	constraint_ballsocketparams_t socket;
	socket.Defaults();
	IPhysicsObject *hung = w.box( "ballsocket", 20, 40, Vector( 60, -600, 280 ) );
	socket.InitWithCurrentObjectState( post, hung, Vector( 0, -600, 280 ) );
	w.env->CreateBallsocketConstraint( post, hung, NULL, socket );

	constraint_fixedparams_t fixed;
	fixed.Defaults();
	IPhysicsObject *base = w.box( "fixed_a", 20, 40, Vector( 0, -400, 120 ), QAngle( 20, 0, 0 ) );
	IPhysicsObject *top = w.box( "fixed_b", 20, 40, Vector( 0, -350, 140 ) );
	fixed.InitWithCurrentObjectState( base, top );
	w.env->CreateFixedConstraint( base, top, NULL, fixed );

	constraint_slidingparams_t sliding;
	sliding.Defaults();
	IPhysicsObject *slider = w.box( "sliding", 20, 40, Vector( 60, -200, 260 ) );
	sliding.InitWithCurrentObjectState( post, slider, Vector( 0, 0.6f, 0.8f ) );
	sliding.limitMin = -100;
	sliding.limitMax = 100;
	sliding.SetFriction( 500 );
	w.env->CreateSlidingConstraint( post, slider, NULL, sliding );

	for ( int i = 0; i < 3; i++ )
	{
		static const char *names[] = { "rope", "rod", "range" };
		constraint_lengthparams_t length;
		length.Defaults();
		IPhysicsObject *swung = w.box( names[i], 20, 40, Vector( 90, i * 150.0f, 280 ) );
		length.InitWorldspace( post, swung, Vector( 0, i * 150.0f, 280 ), Vector( 70, i * 150.0f, 280 ), i == 1 );
		if ( i == 2 )
		{
			length.totalLength = 120;
			length.minLength = 60;
		}
		w.env->CreateLengthConstraint( post, swung, NULL, length );
	}

	constraint_pulleyparams_t pulley;
	pulley.Defaults();
	pulley.pulleyPosition[0].Init( 0, 500, 290 );
	pulley.pulleyPosition[1].Init( 0, 600, 290 );
	pulley.totalLength = 300;
	w.env->CreatePulleyConstraint( w.box( "pulley_a", 20, 40, Vector( 0, 500, 140 ) ), w.box( "pulley_b", 20, 60, Vector( 0, 600, 140 ) ), NULL, pulley );

	socket.InitWithCurrentObjectState( post, hung = w.box( "breaks", 20, 400, Vector( 60, 800, 280 ) ), Vector( 0, 800, 280 ) );
	socket.constraint.forceLimit = 300;
	w.env->CreateBallsocketConstraint( post, hung, NULL, socket );

	springparams_t spring;
	spring.constant = 4000;
	spring.naturalLength = 60;
	spring.damping = 50;
	spring.relativeDamping = 10;
	spring.startPosition.Init( 0, 900, 290 );
	spring.endPosition.Init( 0, 900, 200 );
	w.env->CreateSpring( post, w.box( "spring", 20, 40, Vector( 0, 900, 200 ) ), &spring );
	w.run( 6 );
}

// a chain that is pulled apart reports an error
static void free_limits()
{
	World w;
	w.floor();
	IPhysicsObject *post = w.still( Vector( -10, -900, 290 ), Vector( 10, 900, 310 ) );
	Vector turn( 0, 0, 500 );

	constraint_hingeparams_t hinge;
	hinge.Defaults();
	hinge.worldPosition.Init( 0, 0, 280 );
	hinge.worldAxisDirection.Init( 0, 1, 0 );
	hinge.hingeAxis.SetAxisFriction( -180, 180, 0 );
	IPhysicsObject *wheel = w.box( "hinge", 20, 40, Vector( 10, 0, 280 ) );
	Vector around( 0, 700, 0 );
	wheel->SetVelocity( NULL, &around );
	w.env->CreateHingeConstraint( post, wheel, NULL, hinge );

	for ( int locked = 0; locked < 3; locked++ )
	{
		static const char *names[] = { "ragdoll_x", "ragdoll_y", "ragdoll_z" };
		constraint_ragdollparams_t p;
		p.Defaults();
		for ( int axis = 0; axis < 3; axis++ )
			p.axes[axis].SetAxisFriction( axis == locked ? -20 : -180, axis == locked ? 35 : 180, 0 );
		p.constraintToReference[1][3] = 200 + locked * 200;
		p.constraintToReference[2][3] = -10;
		p.constraintToAttached[0][3] = -40;
		IPhysicsObject *hung = w.box( names[locked], 20, 40, Vector( 40, 200 + locked * 200, 290 ) );
		hung->SetVelocity( NULL, &turn );
		w.env->CreateRagdollConstraint( post, hung, NULL, p );
	}
	w.run( 4 );
}

static void constraint_error()
{
	World w;
	w.floor();
	IPhysicsConstraintGroup *chain = group( w );
	IPhysicsObject *post = w.still( Vector( -10, -10, 290 ), Vector( 10, 10, 310 ) );
	IPhysicsObject *link = w.box( "link", 10, 10, Vector( 0, 0, 270 ) );
	constraint_ballsocketparams_t p;
	p.Defaults();
	p.InitWithCurrentObjectState( post, link, Vector( 0, 0, 285 ) );
	w.env->CreateBallsocketConstraint( post, link, chain, p );
	constraint_ragdollparams_t r;
	r.Defaults();
	r.constraintToAttached[2][3] = 25;
	w.env->CreateRagdollConstraint( link, w.box( "end", 10, 10, Vector( 0, 0, 245 ) ), chain, r );
	chain->Activate();
	for ( int i = 0; i < 120; i++ )
	{
		if ( i >= 60 )
			link->SetPosition( Vector( 200, 0, 270 ), vec3_angle, true );
		w.step();
		if ( i % 6 == 0 )
			print( "error", chain->IsInErrorState() ? 1.0f : 0.0f );
	}
	chain->ClearErrorState();
	print( "cleared", chain->IsInErrorState() ? 1.0f : 0.0f );
	w.run( 1 );
}

static void water()
{
	World w;
	w.floor();
	IPhysicsObject *pool = w.still( Vector( -300, -300, 0 ), Vector( 300, 300, 150 ), "water" );
	fluidparams_t p;
	memset( &p, 0, sizeof( p ) );
	p.surfacePlane.Init( 0, 0, 1, 150 );
	p.damping = 0.01f;
	p.contents = CONTENTS_WATER;
	w.env->CreateFluidController( pool, &p );
	w.box( "light", 20, 10, Vector( -100, 0, 250 ), QAngle( 10, 20, 0 ), "wood" )->SetCallbackFlags( CALLBACK_DO_FLUID_SIMULATION | CALLBACK_FLUID_TOUCH );
	w.box( "heavy", 20, 200, Vector( 100, 0, 250 ), QAngle( 10, 20, 0 ) )->SetCallbackFlags( CALLBACK_DO_FLUID_SIMULATION | CALLBACK_FLUID_TOUCH );
	w.run( 5 );
}

static void trigger()
{
	World w;
	w.floor();
	w.still( Vector( -40, -40, 60 ), Vector( 40, 40, 120 ) )->BecomeTrigger();
	w.box( "through", 20, 40, Vector( 0, 0, 300 ), QAngle( 4, 9, 2 ) );
	IPhysicsObject *zone = w.still( Vector( 160, -40, 2 ), Vector( 240, 40, 60 ) );
	zone->BecomeTrigger();
	IPhysicsObject *sleeper = w.box( "sleeper", 20, 40, Vector( 200, 0, 40 ) );
	w.run( 6 );
	Vector up( 0, 0, 40 * 300.0f );
	sleeper->ApplyForceCenter( up );
	w.run( 4 );
	zone->RemoveTrigger();
	w.run( 0.5f );
}

static void hinged()
{
	World w;
	w.floor();
	IPhysicsObject *door = w.solid( "door", collision->BBoxToCollide( Vector( -50, -3, -40 ), Vector( 50, 3, 40 ) ), 30, Vector( 0, 0, 100 ) );
	door->BecomeHinged( 2 );
	Vector push( 400, 0, 0 );
	w.box( "hits", 10, 20, Vector( -100, -150, 100 ) );
	push.Init( 260, 500, 150 );
	w.objects[1]->SetVelocity( &push, NULL );
	w.run( 3 );
}

// each call that the game makes on a single object
static void object_calls()
{
	World w;
	w.floor();
	IPhysicsObject *box = w.box( "box", 20, 40, Vector( 0, 0, 100 ), QAngle( 10, 20, 30 ) );
	CPhysConvex *convex = collision->BBoxToConvex( Vector( -40, -12, -6 ), Vector( 30, 14, 9 ) );
	convertconvexparams_t build;
	build.Defaults();
	build.buildOuterConvexHull = build.buildDragAxisAreas = true;
	IPhysicsObject *slab = w.solid( "slab", collision->ConvertConvexToCollideParams( &convex, 1, build ), 25, Vector( 200, 0, 100 ), QAngle( 40, 0, 15 ) );
	IPhysicsObject *ball = w.ball( "ball", 15, 40, Vector( 400, 0, 100 ) );
	IPhysicsObject *list[] = { box, slab, ball };
	for ( int i = 0; i < 3; i++ )
	{
		IPhysicsObject *o = list[i];
		Vector force( 3000, -500, 800 ), at( 10, 5, 110 ), a, b;
		print( "inertia", o->GetInertia() );
		print( "inverse_inertia", o->GetInvInertia() );
		print( "mass_center", o->GetMassCenterLocalSpace() );
		o->CalculateForceOffset( force, at, &a, &b );
		print( "force_offset", a );
		print( "torque_offset", b );
		o->CalculateVelocityOffset( force, at, &a, &b );
		print( "velocity_offset", a );
		print( "spin_offset", b );
		o->ApplyForceOffset( force, at );
		o->ApplyForceCenter( Vector( 0, 0, 900 ) );
		o->ApplyTorqueCenter( Vector( 300, 200, -100 ) );
		a.Init( 1, 2, 3 );
		o->AddVelocity( &a, &a );
		o->GetVelocityAtPoint( at, &a );
		print( "point_velocity", a );
		print( "energy", o->GetEnergy() );
		print( "drag", o->CalculateLinearDrag( Vector( 0.6f, 0, 0.8f ) ) );
		print( "spin_drag", o->CalculateAngularDrag( Vector( 0, 1, 0 ) ) );
		print( "radius", o->GetSphereRadius() );
		print( "contents", (float)o->GetContents() );
	}
	w.run( 0.5f );
	Vector a, b;
	box->GetImplicitVelocity( &a, &b );
	print( "implicit", a );
	print( "implicit_spin", b );
	static const float masses[] = { -5, 0.25f, 40, 90000 };
	for ( int i = 0; i < 4; i++ )
	{
		box->SetMass( masses[i] );
		print( "mass", box->GetMass() );
	}
	box->SetMass( 40 );
	Vector heavy( 500, 600, 700 );
	box->SetInertia( heavy );
	print( "set_inertia", box->GetInertia() );
	ball->SetSphereRadius( 30 );
	print( "set_radius", ball->GetSphereRadius() );
	slab->EnableGravity( false );
	print( "frame_time", w.env->GetDeltaFrameTime( 4 ) );
	print( "next_frame", w.env->GetNextFrameTime() );
	w.run( 3 );
	box->EnableMotion( false );
	box->EnableMotion( true );
	w.env->ForceObjectsToSleep( list, 3 );
	w.report();
	w.run( 1 );
}

static void other_gravity()
{
	World w;
	w.floor();
	w.env->SetAlternateGravity( Vector( 0, 0, -200 ) );
	Vector g;
	w.env->GetAlternateGravity( &g );
	print( "alternate", g );
	w.box( "normal", 20, 40, Vector( 0, 0, 400 ) );
	w.box( "alternate", 20, 40, Vector( 200, 0, 400 ) )->SetUseAlternateGravity( true );
	w.run( 1.5f );
	w.objects[1]->SetUseAlternateGravity( false );
	w.run( 1.5f );
}

static void collide( const char *name, CPhysCollide *shape )
{
	static char bytes[1 << 20];
	char label[64];
	Vector mins, maxs, center;
	collision->CollideGetAABB( &mins, &maxs, shape, Vector( 3, 4, 5 ), QAngle( 20, 30, 40 ) );
	collision->CollideGetMassCenter( shape, &center );
	Vector areas = collision->CollideGetOrthographicAreas( shape );
	Vector extent = collision->CollideGetExtent( shape, Vector( 1, 2, 3 ), QAngle( 10, 20, 30 ), Vector( 0.6f, 0, 0.8f ) );
	float out[] = { (float)collision->CollideSize( shape ), collision->CollideVolume( shape ), collision->CollideSurfaceArea( shape ), collision->CollideGetRadius( shape ),
		mins.x, mins.y, mins.z, maxs.x, maxs.y, maxs.z, center.x, center.y, center.z, areas.x, areas.y, areas.z, extent.x, extent.y, extent.z };
	sprintf( label, "%s measures", name );
	print( label, out, sizeof( out ) / sizeof( out[0] ) );

	int size = collision->CollideWrite( bytes, shape );
	printf( "%s %s bytes ", scene, name );
	for ( int i = 0; i < size; i++ )
		printf( "%02x", (unsigned char)bytes[i] );
	printf( "\n" );

	Vector *verts;
	int count = collision->CreateDebugMesh( shape, &verts );
	sprintf( label, "%s mesh", name );
	print( label, (float *)verts, MIN( count, 60 ) * 3 );
	collision->DestroyDebugMesh( count, verts );
}

static CPhysConvex *hull( int points, float size, int seed )
{
	static Vector at[64];
	Vector *list[64];
	unsigned int r = seed;
	for ( int i = 0; i < points; i++ )
	{
		for ( int k = 0; k < 3; k++ )
		{
			r = r * 1103515245u + 12345u;
			at[i][k] = ( (float)( ( r >> 16 ) & 0x7fff ) / 16384.0f - 1.0f ) * size;
		}
		list[i] = &at[i];
	}
	return collision->ConvexFromVerts( list, points );
}

static CPhysCollide *compound()
{
	CPhysConvex *parts[3] = { collision->BBoxToConvex( Vector( -40, -8, -8 ), Vector( 40, 8, 8 ) ),
		collision->BBoxToConvex( Vector( -8, -40, -8 ), Vector( 8, 40, 8 ) ), hull( 12, 20, 7 ) };
	for ( int i = 0; i < 3; i++ )
		collision->SetConvexGameData( parts[i], i + 1 );
	return collision->ConvertConvexToCollide( parts, 3 );
}

static void shapes()
{
	collide( "box", collision->BBoxToCollide( Vector( -20, -20, -20 ), Vector( 20, 20, 20 ) ) );
	collide( "slab", collision->BBoxToCollide( Vector( -300, -2, 0 ), Vector( 11, 9, 0.5f ) ) );
	collide( "compound", compound() );
	for ( int i = 0; i < 6; i++ )
	{
		char name[16];
		sprintf( name, "hull%d", i );
		CPhysConvex *convex = hull( 6 + i * 5, 10.0f + i * 15, i + 1 );
		print( name, collision->ConvexVolume( convex ) );
		collide( name, collision->ConvertConvexToCollide( &convex, 1 ) );
	}
	float planes[] = { 1, 0, 0, 32, -1, 0, 0, 32, 0, 1, 0, 16, 0, -1, 0, 16, 0, 0, 1, 24, 0, 0, -1, 24, 0.70710678f, 0, 0.70710678f, 30 };
	CPhysConvex *cut = collision->ConvexFromPlanes( planes, 7, 0.25f );
	CPolyhedron *poly = collision->PolyhedronFromConvex( cut, false );
	float counts[] = { (float)poly->iVertexCount, (float)poly->iIndexCount, (float)poly->iLineCount, (float)poly->iPolygonCount };
	print( "polyhedron", counts, 4 );
	CPhysConvex *again = collision->ConvexFromConvexPolyhedron( *poly );
	poly->Release();
	collide( "planes", collision->ConvertConvexToCollide( &cut, 1 ) );
	collide( "polyhedron", collision->ConvertConvexToCollide( &again, 1 ) );
	CPhysPolysoup *soup = collision->PolysoupCreate();
	for ( int i = 0; i < 6; i++ )
		for ( int j = 0; j < 6; j++ )
		{
			Vector a( i * 64.0f, j * 64.0f, ( i * j % 3 ) * 10.0f ), b( a.x + 64, a.y, ( ( i + 1 ) * j % 3 ) * 10.0f ), c( a.x + 64, a.y + 64, ( ( i + 1 ) * ( j + 1 ) % 3 ) * 10.0f );
			collision->PolysoupAddTriangle( soup, c, b, a, 0 );
		}
	collide( "soup", collision->ConvertPolysoupToCollide( soup, false ) );
	collision->PolysoupDestroy( soup );
}

static void trace_result( const char *name, int index, const trace_t &t )
{
	char label[48];
	float out[] = { t.fraction, t.endpos.x, t.endpos.y, t.endpos.z, t.plane.normal.x, t.plane.normal.y, t.plane.normal.z, t.plane.dist,
		t.startsolid ? 1.0f : 0.0f, t.allsolid ? 1.0f : 0.0f, (float)t.contents, t.startpos.x, t.startpos.y, t.startpos.z };
	sprintf( label, "%s %d", name, index );
	print( label, out, sizeof( out ) / sizeof( out[0] ) );
}

static void traces()
{
	CPhysCollide *shape = compound();
	CPhysCollide *sweep = collision->BBoxToCollide( Vector( -6, -9, -3 ), Vector( 6, 9, 3 ) );
	for ( int i = 0; i < 48; i++ )
	{
		float a = i * 0.7f, reach = i % 4 == 3 ? 0.0f : 1.0f;
		Vector start( 90 * cosf( a ), 90 * sinf( a ), ( i % 7 ) * 8.0f - 24 );
		if ( i % 4 == 3 )
			start *= ( i % 5 ) * 0.2f;
		Vector end = start - Vector( start.x * 2, start.y * 1.8f, start.z * 1.5f ) * reach;
		Vector size( ( i % 3 ) * 8.0f, ( i % 3 ) * 8.0f, ( i % 3 ) * 18.0f );
		QAngle angles( i * 11, i * 7, i * 5 );
		trace_t t;
		Ray_t ray;
		ray.Init( start, end, -size, size );
		memset( &t, 0, sizeof( t ) );
		collision->TraceBox( ray, shape, vec3_origin, angles, &t );
		trace_result( "box", i, t );
		memset( &t, 0, sizeof( t ) );
		print( "aligned_hit", collision->TraceBoxAA( ray, shape, &t ) ? 1.0f : 0.0f );
		trace_result( "aligned", i, t );
		memset( &t, 0, sizeof( t ) );
		collision->TraceCollide( start, end, sweep, QAngle( i * 3, 0, i ), shape, vec3_origin, angles, &t );
		trace_result( "collide", i, t );
	}
}

static const char SOLID_TEXT[] =
	"solid {\n\"index\" \"2\"\n\"name\" \"leg\"\n\"parent\" \"hip\"\n\"mass\" \"14.5\"\n\"surfaceprop\" \"flesh\"\n\"damping\" \"0.01\"\n"
	"\"rotdamping\" \"1.5\"\n\"drag\" \"0.5\"\n\"inertia\" \"10\"\n\"volume\" \"900\"\n\"contents\" \"65536\"\n\"massCenterOverride\" \"1 2 3\"\n\"masscenteroverride\" \"4 5 6\"\n\"rollingDrag\" \"0.3\"\n}\n"
	"ragdollconstraint {\n\"parent\" \"0\"\n\"child\" \"1\"\n\"xmin\" \"-10\"\n\"xmax\" \"20\"\n\"xfriction\" \"0.5\"\n\"ymin\" \"-30\"\n\"ymax\" \"40\"\n\"yfriction\" \"0.6\"\n\"zmin\" \"-50\"\n\"zmax\" \"60\"\n\"zfriction\" \"0.7\"\n}\n"
	"collisionrules {\n\"collisionpair\" \"1,3\"\n\"collisionpair\" \"2,4\"\n}\n"
	"collisionrules {\n\"selfcollisions\" \"0\"\n\"collisionpair\" \"1,3\"\n\"collisionpair\" \"2,4\"\n}\n"
	"animatedfriction {\n\"animfrictionmin\" \"1\"\n\"animfrictionmax\" \"400\"\n\"animfrictiontimein\" \"0.5\"\n\"animfrictiontimeout\" \"0.3\"\n\"animfrictiontimehold\" \"0.1\"\n}\n"
	"fluid {\n\"index\" \"3\"\n\"damping\" \"0.02\"\n\"surfaceprop\" \"water\"\n\"surfaceplane\" \"0 0 1 64\"\n\"currentvelocity\" \"1 2 3\"\n\"contents\" \"32\"\n}\n";

class Rules : public IVPhysicsKeyHandler
{
public:
	void ParseKeyValue( void *, const char *key, const char *value ) { printf( "%s unknown %s %s\n", scene, key, value ); }
	void SetDefaults( void * ) {}
};

static void parse()
{
	Rules rules;
	unsigned int set = 1;
	IVPhysicsKeyParser *parser = collision->VPhysicsKeyParserCreate( SOLID_TEXT );
	while ( !parser->Finished() )
	{
		const char *block = parser->GetCurrentBlockName();
		printf( "%s block %s\n", scene, block );
		if ( !strcmp( block, "solid" ) )
		{
			solid_t s;
			memset( &s, 0, sizeof( s ) );
			parser->ParseSolid( &s, &rules );
			float out[] = { (float)s.index, (float)s.contents, s.params.mass, s.params.damping, s.params.rotdamping, s.params.dragCoefficient,
				s.params.inertia, s.params.volume, s.massCenterOverride.x, s.massCenterOverride.y, s.massCenterOverride.z,
				s.params.massCenterOverride ? 1.0f : 0.0f, s.params.rotInertiaLimit };
			print( "solid", out, 13 );
			printf( "%s names %s %s %s\n", scene, s.name, s.parent, s.surfaceprop );
		}
		else if ( !strcmp( block, "ragdollconstraint" ) )
		{
			constraint_ragdollparams_t c;
			c.Defaults();
			parser->ParseRagdollConstraint( &c, &rules );
			float out[] = { (float)c.parentIndex, (float)c.childIndex, c.axes[0].minRotation, c.axes[0].maxRotation, c.axes[0].torque,
				c.axes[1].minRotation, c.axes[1].maxRotation, c.axes[1].torque, c.axes[2].minRotation, c.axes[2].maxRotation, c.axes[2].torque,
				c.useClockwiseRotations ? 1.0f : 0.0f };
			print( "ragdoll", out, 12 );
		}
		else if ( !strcmp( block, "collisionrules" ) )
		{
			ragdollcollisionrules_t r;
			memset( &r, 0, sizeof( r ) );
			r.Defaults( physics, physics->FindOrCreateCollisionSet( set, 8 ) );
			parser->ParseCollisionRules( &r, NULL );
			print( "selfcollisions", (float)r.bSelfCollisions );
			float pairs[64];
			for ( int i = 0; i < 64; i++ )
				pairs[i] = r.pCollisionSet->ShouldCollide( i / 8, i % 8 ) ? 1.0f : 0.0f;
			print( "pairs", pairs, 64 );
			set++;
		}
		else if ( !strcmp( block, "animatedfriction" ) )
		{
			ragdollanimatedfriction_t f;
			memset( &f, 0, sizeof( f ) );
			parser->ParseRagdollAnimatedFriction( &f, NULL );
			float out[] = { f.minFriction, f.maxFriction, f.timeIn, f.timeOut, f.timeHold };
			print( "friction", out, 5 );
		}
		else if ( !strcmp( block, "fluid" ) )
		{
			fluid_t f;
			memset( &f, 0, sizeof( f ) );
			parser->ParseFluid( &f, &rules );
			float out[] = { (float)f.index, f.params.damping, f.params.surfacePlane.x, f.params.surfacePlane.z, f.params.surfacePlane.w,
				f.params.currentVelocity.x, (float)f.params.contents };
			print( "fluid", out, 7 );
		}
		else
			parser->SkipBlock();
	}
	collision->VPhysicsKeyParserDestroy( parser );
}

static void surfaces()
{
	for ( int i = 0; i < props->SurfacePropCount(); i++ )
	{
		surfacedata_t *d = props->GetSurfaceData( i );
		float out[] = { d->physics.friction, d->physics.elasticity, d->physics.density, d->physics.thickness, d->physics.dampening,
			d->audio.reflectivity, d->audio.hardnessFactor, d->audio.roughnessFactor, d->audio.roughThreshold, d->audio.hardThreshold,
			d->audio.hardVelocityThreshold };
		print( props->GetPropName( i ), out, 11 );
	}
}

static const char SURFACES[] =
	"\"default\" {\n\"density\" \"2000\"\n\"elasticity\" \"0.25\"\n\"friction\" \"0.8\"\n\"dampening\" \"0.0\"\n\"walkLeft\" \"Step.Left\"\n\"walkRight\" \"Step.Right\"\n\"impacthard\" \"Hit.Hard\"\n\"rolling\" \"Roll\"\n"
	"\"audioreflectivity\" \"0.66\"\n\"audiohardnessfactor\" \"1.0\"\n\"audioroughnessfactor\" \"1.0\"\n\"scrapeRoughThreshold\" \"0.5\"\n\"impactHardThreshold\" \"0.5\"\n\"audioHardMinVelocity\" \"500\"\n\"gamematerial\" \"C\"\n\"jumpfactor\" \"1.0\"\n\"maxspeedfactor\" \"1.0\"\n\"climbable\" \"0\"\n}\n"
	"\"metal\" {\n\"thickness\" \"0.1\"\n\"density\" \"2700\"\n\"elasticity\" \"0.2\"\n\"friction\" \"0.8\"\n\"runLeft\" \"Run.Left\"\n\"runRight\" \"Run.Right\"\n\"gamematerial\" \"M\"\n}\n"
	"\"rubber\" {\n\"base\" \"default\"\n\"elasticity\" \"0.9\"\n\"density\" \"1500\"\n}\n"
	"\"ice\" {\n\"friction\" \"0.1\"\n\"elasticity\" \"0.1\"\n\"density\" \"917\"\n}\n"
	"\"gel\" {\n\"friction\" \"0.0\"\n\"elasticity\" \"0.0\"\n\"gamematerial\" \"29\"\n}\n"
	"\"wood\" {\n\"density\" \"700\"\n\"friction\" \"0.8\"\n\"elasticity\" \"0.1\"\n}\n"
	"\"flesh\" {\n\"density\" \"900\"\n\"friction\" \"0.9\"\n\"elasticity\" \"0.3\"\n}\n"
	"\"water\" {\n\"density\" \"1000\"\n\"friction\" \"0.8\"\n\"elasticity\" \"0.1\"\n}\n"
	"\"player\" {\n\"density\" \"1000\"\n\"friction\" \"0.5\"\n\"elasticity\" \"0.001\"\n}\n"
	"\"player_control_clip\" {\n\"density\" \"1000\"\n\"friction\" \"0.5\"\n\"elasticity\" \"0.001\"\n}\n";

static unsigned int seed;
static float between( float lo, float hi )
{
	seed = seed * 1103515245u + 12345u;
	return lo + ( hi - lo ) * ( ( seed >> 16 ) & 0x7fff ) / 32767.0f;
}

static void hex( const char *label, const void *data, int size )
{
	printf( "%s %s %d ", scene, label, size );
	for ( int i = 0; i < size; i++ )
		printf( "%02x", ( (const unsigned char *)data )[i] );
	printf( "\n" );
}

// packed collision text, without the few bytes before its values that no library ever writes
static void hex_packed( const char *label, const vcollide_t &c )
{
	static char bytes[1 << 16];
	memcpy( bytes, c.pKeyValues, c.descSize );
	const unsigned short *header = (const unsigned short *)bytes;
	int tokens = header[2], strings = header[3], values = header[5];
	const unsigned short *offsets = header + 6 + tokens * 4;
	int end = ( 6 + tokens * 4 + strings ) * 2;
	if ( strings )
		end += offsets[strings - 1] + strlen( (const char *)( offsets + strings ) + offsets[strings - 1] ) + 1;
	memset( bytes + end, 0, values - end );
	hex( label, bytes, c.descSize );
}

static void read_packed( vcollide_t *c )
{
	Rules rules;
	IVPhysicsKeyParser *parser = collision->VPhysicsKeyParserCreate( c );
	for ( int n = 0; !parser->Finished() && n < 40; n++ )
	{
		const char *block = parser->GetCurrentBlockName();
		printf( "%s packed_block %s\n", scene, block );
		if ( !strcmp( block, "solid" ) || !strcmp( block, "staticsolid" ) )
		{
			solid_t s;
			memset( &s, 0, sizeof( s ) );
			parser->ParseSolid( &s, &rules );
			float out[] = { (float)s.index, (float)s.contents, s.params.mass, s.params.damping, s.params.rotdamping, s.params.dragCoefficient,
				s.params.inertia, s.params.volume, s.massCenterOverride.x, s.massCenterOverride.y, s.massCenterOverride.z,
				s.params.rotInertiaLimit };
			print( "packed_solid", out, 12 );
			printf( "%s packed_names %s %s %s\n", scene, s.name, s.parent, s.surfaceprop );
		}
		else if ( !strcmp( block, "fluid" ) )
		{
			fluid_t f;
			memset( &f, 0, sizeof( f ) );
			parser->ParseFluid( &f, &rules );
			float out[] = { (float)f.index, f.params.damping, f.params.surfacePlane.x, f.params.surfacePlane.z, f.params.surfacePlane.w,
				f.params.currentVelocity.x, (float)f.params.contents };
			print( "packed_fluid", out, 7 );
		}
		else if ( !strcmp( block, "ragdollconstraint" ) )
		{
			constraint_ragdollparams_t p;
			p.Defaults();
			parser->ParseRagdollConstraint( &p, &rules );
			print( "packed_ragdoll", &p.axes[0].minRotation, 9 );
		}
		else if ( !strcmp( block, "surfaceproptable" ) )
		{
			int table[128];
			memset( table, 0, sizeof( table ) );
			parser->ParseSurfaceTable( table, &rules );
			hex( "packed_table", table, 40 );
		}
		else if ( ( n & 1 ) && strcmp( block, "collisionrules" ) )
			parser->ParseCustom( NULL, &rules );
		else
			parser->SkipBlock();
	}
	collision->VPhysicsKeyParserDestroy( parser );
}

static void load( const char *name, CPhysCollide **shapes, int count, const char *text, bool scale )
{
	static char bytes[1 << 20];
	int at = 0;
	for ( int i = 0; i < count; i++ )
	{
		int size = collision->CollideWrite( bytes + at + 4, shapes[i] );
		memcpy( bytes + at, &size, 4 );
		at += size + 4;
	}
	int length = strlen( text ) + 1;
	memcpy( bytes + at, text, length );
	vcollide_t c;
	collision->VCollideLoad( &c, count, bytes, at + length );
	char label[64];
	sprintf( label, "%s packed", name );
	hex_packed( label, c );
	read_packed( &c );
	static const float SCALES[] = { 0.5f, 1, 2.75f, 0.01f, 40 };
	for ( int i = 0; scale && i < 5; i++ )
	{
		vcollide_t d;
		collision->DuplicateAndScale( &d, &c, SCALES[i] );
		sprintf( label, "%s scaled%d", name, i );
		hex_packed( label, d );
		for ( int j = 0; j < d.solidCount; j++ )
		{
			sprintf( label, "%s_scaled%d_%d", name, i, j );
			if ( d.solids[j] )
				collide( label, d.solids[j] );
			else
				printf( "%s %s none\n", scene, label );
		}
		collision->VCollideUnload( &d );
	}
	collision->VCollideUnload( &c );
}

// vectors need all their numbers, because retail reads leftover memory for missing ones
static const char *TEXTS[] =
{
	SOLID_TEXT, "", "}", "solid {", "solid {\n\"index\"", "a b c d } } solid {\n\"index\" \"1\"\n}",
	"solid {\n\"index\" \"0\"\n\"mass\" \"1\"\n\"damping\" \"1\"\n\"drag\" \"1.0\"\n\"unknown\" \"1.0\"\n\"unknown\" \"other\"\n\"rollingdrag\" \"0.5\"\n\"surfaceprop\" \"METAL\"\n\"name\" \"metal\"\n"
	"\"massCenterOverride\" \"1 0 -3.5\"\n\"rotInertiaLimit\" \"0.05\"\n\"Volume\" \"1e6\"\n\"contents\" \"-1\"\n}\n",
	"staticsolid {\n\"index\" \"7\"\n\"contents\" \"1\"\n}\nvehicle {\n\"wheelsperaxle\" \"2\"\naxle {\n\"offset\" \"0 60 10\"\nwheel {\n\"radius\" \"18\"\n}\n}\nsolid {\n\"mass\" \"3\"\n}\n}\n"
	"surfaceproptable {\n\"default\" \"1\"\n\"metal\" \"2\"\n\"nothing\" \"300\"\n}\n",
	"fluid {\n\"surfaceplane\" \"0 0 1 64\"\n\"surfaceplane\" \"0 0 1 64\"\n\"currentvelocity\" \"0 0 0\"\n\"damping\" \"0\"\n\"contents\" \"0\"\n}\n"
	"collisionrules {\n\"collisionpair\" \"1\"\n\"collisionpair\" \",\"\n\"collisionpair\" \"1,1\"\n\"collisionpair\" \" 70000 , -2 \"\n\"selfcollisions\" \"65537\"\n}\n",
	"// comment\nSOLID {\n\"INDEX\" \"5\"\n// \"mass\" \"2\"\n\"mass\" \"heavy\"\n}\n\"solid\" \"{\"\n\"index\" \"9\"\n\"}\"\neditparams {\n\"rootname\" \"\"\n\"totalmass\" \"85.0\"\n\"concave\" \"1\"\n}\n",
	"one {\ntwo {\nthree {\nfour {\nfive {\n\"solid\" \"fluid\"\nsolid {\n\"index\" \"3\"\nfluid {\n\"index\" \"3\"\n}\n\"index\" \"4\"\n}\n}\n}\n}\n}\n}\nbreak {\n\"model\" \"a.mdl\"\n\"health\" \"0\"\n\"health\" \"0\"\n}\n",
};

static void packs()
{
	CPhysCollide *box = collision->BBoxToCollide( Vector( -20, -20, -20 ), Vector( 20, 20, 20 ) );
	char name[16];
	for ( int i = 0; i < (int)( sizeof( TEXTS ) / sizeof( TEXTS[0] ) ); i++ )
	{
		sprintf( name, "text%d", i );
		load( name, &box, 1, TEXTS[i], false );
	}

	static char text[60000];
	char *p = text;
	for ( int i = 0; i < 60; i++ )
	{
		p += sprintf( p, "solid {\n\"index\" \"%d\"\n\"name\" \"part%d\"\n\"mass\" \"%g\"\n\"other%d\" \"", i, i % 13, i * 0.37f, i );
		for ( int j = 0; j < i * 7; j++ )
			*p++ = 'A' + j % 26;
		p += sprintf( p, "\"\n}\n" );
	}
	load( "big", &box, 1, text, false );

	static const char *BLOCKS[] = { "solid", "fluid", "ragdollconstraint", "animatedfriction", "collisionrules", "staticsolid", "vehicle", "break", "Solid" };
	static const char *NESTED[] = { "axle", "wheel", "steering" };
	static const char *KEYS[] = { "index", "mass", "name", "surfaceprop", "massCenterOverride", "contents", "surfaceplane", "xmin", "zfriction",
		"animfrictionmax", "selfcollisions", "collisionpair", "rollingdrag", "zzz", "parent", "child" };
	static const char *VALUES[] = { "0", "1", "-1", "2.5", "1e10", "1 2 3", "1 2 3 4", "1,2", "3,", "metal", "", "1x0", "  7", "+4", "default", "1 2" };
	seed = 11;
	for ( int i = 0; i < 60; i++ )
	{
		p = text;
		int depth = 0;
		for ( int j = 0; j < 40; j++ )
		{
			int what = (int)between( 0, 9.99f );
			if ( !depth || ( what == 0 && depth < 8 ) )
			{
				p += sprintf( p, "%s {\n", depth ? NESTED[(int)between( 0, 2.99f )] : BLOCKS[(int)between( 0, 8.99f )] );
				depth++;
			}
			else if ( what == 1 )
			{
				p += sprintf( p, "}\n" );
				depth--;
			}
			else
			{
				const char *key = KEYS[(int)between( 0, 15.99f )];
				const char *value = VALUES[(int)between( 0, 15.99f )];
				if ( !strcmp( key, "massCenterOverride" ) )
					value = "1 -2.5 3";
				if ( !strcmp( key, "surfaceplane" ) )
					value = "0 0.5 1 64";
				p += sprintf( p, "\"%s\" \"%s\"\n", key, value );
			}
		}
		while ( depth-- > 0 )
			p += sprintf( p, "}\n" );
		sprintf( name, "random%d", i );
		load( name, &box, 1, text, false );
	}
}

static void scales()
{
	CPhysCollide *shapes[8] = { collision->BBoxToCollide( Vector( -20, -20, -20 ), Vector( 20, 20, 20 ) ), compound(),
		collision->BBoxToCollide( Vector( -300, -2, 0 ), Vector( 11, 9, 0.5f ) ) };
	for ( int i = 0; i < 5; i++ )
	{
		CPhysConvex *convex = hull( 8 + i * 11, 6.0f + i * 20, i + 30 );
		shapes[i + 3] = collision->ConvertConvexToCollide( &convex, 1 );
	}
	load( "shapes", shapes, 8, SOLID_TEXT, true );
}

class Terrain : public IVirtualMeshEvent
{
public:
	Terrain( int size, float step, float height )
	{
		count = triangles = 0;
		lo.Init( 1e9f, 1e9f, 1e9f );
		hi = -lo;
		for ( int y = 0; y <= size; y++ )
			for ( int x = 0; x <= size; x++ )
			{
				float from = x - size * 0.5f;
				Vector v( from * step, ( y - size * 0.5f ) * step, height ? between( -height, height ) - from * from * height * 0.1f : 0 );
				VectorMin( lo, v, lo );
				VectorMax( hi, v, hi );
				verts[count++] = v;
			}
		for ( int y = 0; y < size; y++ )
			for ( int x = 0; x < size; x++ )
			{
				int a = y * ( size + 1 ) + x;
				int corners[] = { a, a + size + 2, a + 1, a, a + size + 1, a + size + 2 };
				for ( int i = 0; i < 6; i++ )
					indices[triangles * 3 + i] = (unsigned short)corners[i];
				triangles += 2;
			}
	}
	void GetVirtualMesh( void *, virtualmeshlist_t *list )
	{
		list->pVerts = verts;
		list->indexCount = triangles * 3;
		list->triangleCount = triangles;
		list->vertexCount = count;
		list->surfacePropsIndex = 0;
		list->pHull = NULL;
		memcpy( list->indices, indices, triangles * 6 );
	}
	void GetWorldspaceBounds( void *, Vector *mins, Vector *maxs )
	{
		*mins = lo;
		*maxs = hi;
	}
	void GetTrianglesInSphere( void *, const Vector &, float, virtualmeshtrianglelist_t *list )
	{
		list->triangleCount = triangles;
		for ( int i = 0; i < triangles; i++ )
			list->triangleIndices[i] = i;
	}

	int count, triangles;
	Vector lo, hi, verts[1200];
	unsigned short indices[3072];
};

static void terrain()
{
	static const struct { int size; float step, height; } KINDS[] = { { 1, 64, 5 }, { 2, 64, 0 }, { 4, 48, 12 }, { 8, 40, 10 }, { 8, 40, 0 },
		{ 15, 24, 6 }, { 16, 30, 9 }, { 16, 30, 0 }, { 22, 20, 25 }, { 22, 20, 0 }, { 3, 200, 90 } };
	for ( int i = 0; i < (int)( sizeof( KINDS ) / sizeof( KINDS[0] ) ); i++ )
	{
		float height = KINDS[i].height;
		seed = i + 5;
		Terrain t( KINDS[i].size, KINDS[i].step, height );
		virtualmeshparams_t p;
		p.pMeshEventHandler = &t;
		p.userData = NULL;
		p.buildOuterHull = true;
		CPhysCollide *mesh = collision->CreateVirtualMesh( p );
		static char bytes[1 << 16];
		char label[32];
		sprintf( label, "mesh%d", i );
		int size = collision->CollideSize( mesh );
		collision->CollideWrite( bytes, mesh );
		hex( label, bytes, size );
		print( label, collision->CollideGetRadius( mesh ) );
		{
			World w;
			objectparams_t o = object_params( 1 );
			w.env->CreatePolyObjectStatic( mesh, props->GetSurfaceIndex( "default" ), vec3_origin, vec3_angle, &o );
			w.box( "a", 8, 20, Vector( 3, 4, 60 + height ), QAngle( 10, 20, 30 ) );
			w.box( "b", 6, 40, Vector( -20, 9, 90 + height ), QAngle( 45, 0, 35 ) );
			w.ball( "c", 7, 20, Vector( 12, -14, 75 + height ) );
			w.run( 2 );
		}
		collision->DestroyCollide( mesh );
	}
}

static void sweeps()
{
	static const float GAPS[] = { 0, 0.001f, 0.01f, 0.02f, 0.03125f, 0.03f, 0.05f, 0.0625f, -0.001f, -0.01f, -0.03125f, 0.5f };
	const Vector half[] = { Vector( 20, 20, 20 ), Vector( 40, 20, 4 ), Vector( 40, 40, 20 ), Vector( 30, 30, 30 ), Vector( 30, 30, 30 ) };
	CPhysConvex *simple = hull( 10, 30, 3 ), *detailed = hull( 30, 30, 4 );
	CPhysCollide *shapes[] = { collision->BBoxToCollide( -half[0], half[0] ), collision->BBoxToCollide( -half[1], half[1] ), compound(),
		collision->ConvertConvexToCollide( &simple, 1 ), collision->ConvertConvexToCollide( &detailed, 1 ) };
	seed = 77;
	for ( int i = 0; i < 6000; i++ )
	{
		int k = i % 5;
		Vector size( 0, 0, 0 ), start, end;
		QAngle angles( 0, 0, 0 );
		if ( i % 3 )
		{
			size.x = between( 0, 16 );
			size.y = between( 0, 16 );
			size.z = between( 0, 36 );
		}
		if ( i % 4 == 0 )
			for ( int j = 0; j < 3; j++ )
				angles[j] = between( -180, 180 );
		for ( int j = 0; j < 3; j++ )
		{
			start[j] = between( -90, 90 );
			end[j] = i % 14 == 0 ? start[j] : between( -90, 90 );
		}
		if ( i % 2 )
		{
			// graze a face, sliding along it or crossing it at a shallow angle
			int axis = (int)between( 0, 2.99f );
			float side = i % 8 < 4 ? 1.0f : -1.0f;
			start[axis] = side * ( half[k][axis] + size[axis] + GAPS[(int)between( 0, 11.99f )] );
			end[axis] = side * ( half[k][axis] + size[axis] + GAPS[(int)between( 0, 11.99f )] );
			if ( i % 7 == 0 )
				end = start + ( end - start ) * 0.001f;
		}
		trace_t t;
		Ray_t ray;
		ray.Init( start, end, -size, size );
		memset( &t, 0, sizeof( t ) );
		collision->TraceBox( ray, shapes[k], vec3_origin, angles, &t );
		trace_result( "sweep", i, t );
		if ( i % 6 == 0 )
		{
			memset( &t, 0, sizeof( t ) );
			collision->TraceCollide( start, end, shapes[( k + 1 ) % 5], angles, shapes[k], vec3_origin, vec3_angle, &t );
			trace_result( "solid", i, t );
		}
	}
}

static void edges()
{
	static const char *NAMES[] = { "p", "q", "r", "s" };
	for ( int i = 0; i < 40; i++ )
	{
		seed = 900 + i;
		World w;
		w.every = 30;
		w.floor();
		w.still( Vector( -80, -2, 0 ), Vector( 80, 2, 40 ), "default", QAngle( i % 4 == 0 ? 45 : 0, between( 0, 180 ), 0 ) );
		for ( int j = 0; j < 4; j++ )
		{
			Vector half, at;
			QAngle angles;
			half.x = between( 3, 40 );
			half.y = between( 1, 8 );
			half.z = between( 1, 8 );
			for ( int k = 0; k < 3; k++ )
				angles[k] = i % 3 == 0 ? 45 * (int)between( 0, 7 ) : between( -180, 180 );
			at.x = between( -20, 20 );
			at.y = between( -12, 12 );
			at.z = 60 + j * 30;
			w.solid( NAMES[j], collision->BBoxToCollide( -half, half ), between( 5, 80 ), at, angles );
		}
		w.run( 3 );
	}
}

static void crowd()
{
	const int COUNT = 220;
	for ( int kind = 0; kind < 3; kind++ )
	{
		World w;
		w.every = 60;
		w.floor();
		seed = 5 + kind;
		IPhysicsObject *all[COUNT];
		objectparams_t p = object_params( 10 );
		CPhysCollide *shape = collision->BBoxToCollide( Vector( -4, -4, -4 ), Vector( 4, 4, 4 ) );
		for ( int i = 0; i < COUNT; i++ )
		{
			Vector at( ( i % 7 ) * 10 - 30, ( i / 7 % 7 ) * 10 - 30, 12 + i / 49 * 10 );
			at.x += between( -1, 1 );
			at.y += between( -1, 1 );
			all[i] = w.env->CreatePolyObject( shape, props->GetSurfaceIndex( "metal" ), at, vec3_angle, &p );
			if ( kind )
				all[i]->SetCollisionHints( i % 3 == 0 ? COLLISION_HINT_DEBRIS : i % 3 == 1 ? COLLISION_HINT_STATICSOLID :
					i % 2 ? 0 : COLLISION_HINT_DEBRIS | COLLISION_HINT_STATICSOLID );
			if ( kind == 2 && i % 11 == 0 )
				all[i]->EnableMotion( false );
			all[i]->Wake();
		}
		w.box( "large", 60, 400, Vector( 0, 0, 160 ) )->SetCollisionHints( kind ? COLLISION_HINT_STATICSOLID : 0 );
		for ( int s = 0; s < 120; s++ )
		{
			w.step();
			for ( int i = 0; s == 40 && i < COUNT; i += 5 )
			{
				Vector at( 0, 0, 30 );
				at.x = between( -200, 200 );
				at.y = between( -200, 200 );
				all[i]->SetPosition( at, vec3_angle, true );
			}
			for ( int i = 0; s == 60 && kind == 2 && i < COUNT; i += 11 )
				all[i]->EnableMotion( true );
			for ( int i = 0; s == 80 && i < COUNT; i += 7 )
				all[i]->RecheckCollisionFilter();
		}
		for ( int i = 0; i < COUNT; i++ )
		{
			Vector at;
			QAngle angles;
			char label[32];
			all[i]->GetPosition( &at, &angles );
			sprintf( label, "crowd%d_%d", kind, i );
			print( label, at );
		}
	}
}

// environments destroyed with everything still in them
static void teardown()
{
	for ( int i = 0; i < 6; i++ )
	{
		World *w = new World;
		w->floor();
		objectparams_t p = object_params( 10 );
		CPhysCollide *shape = collision->BBoxToCollide( Vector( -4, -4, -4 ), Vector( 4, 4, 4 ) );
		for ( int j = 0; j < i * 60; j++ )
			w->env->CreatePolyObject( shape, 0, Vector( j % 9 * 9, j / 9 % 9 * 9, 5 + j / 81 * 9 ), vec3_angle, &p )->Wake();
		if ( i & 1 )
		{
			Pusher *push = new Pusher;
			push->kind = IMotionEvent::SIM_LOCAL_ACCELERATION;
			w->env->CreateMotionController( push )->AttachObject( w->box( "x", 9, 9, Vector( 0, 0, 200 ) ), true );
		}
		w->run( i * 0.1f );
		if ( i == 5 )
			w->env->EnableDeleteQueue( false );
		delete w;
	}
}

// qhull's option parser, which the interface only reaches with two fixed strings. 32-bit Windows only, because it is found by its machine code
static void flags()
{
#if defined( _WIN32 ) && !defined( _WIN64 )
	static const char WARNING[] = "qhull warning: output file undefined (stdout)";
	const int SIZE = 0x958, NAME = 0x22c, FOUT = 0x7e8, FERR = 0x7ec;
	BYTE *base = (BYTE *)GetModuleHandleA( "vphysics.dll" );
	if ( !base )
	{
		printf( "%s needs a library named vphysics.dll\n", scene );
		return;
	}
	int length = ( (IMAGE_NT_HEADERS *)( base + ( (IMAGE_DOS_HEADER *)base )->e_lfanew ) )->OptionalHeader.SizeOfImage;
	BYTE *text = NULL, *code = NULL;
	for ( int i = 0; !text && i < length - (int)sizeof( WARNING ); i++ )
		if ( !memcmp( base + i, WARNING, sizeof( WARNING ) - 1 ) )
			text = base + i;
	// cmp fout, 0 / jne / push text
	for ( int i = 0; text && !code && i < length - 14; i++ )
		if ( base[i] == 0x83 && base[i + 1] == 0x3d && base[i + 7] == 0x75 && base[i + 9] == 0x68 && *(BYTE **)( base + i + 10 ) == text )
			code = base + i;
	if ( !code )
	{
		printf( "%s cannot find qh_initflags\n", scene );
		return;
	}
	BYTE *qh = *(BYTE **)( code + 2 ) - FOUT;
	BYTE *start = base + ( ( code - base ) & ~15 );
	while ( start > base && memcmp( start, "\x55\x8b\xec", 3 ) )
		start -= 16;
	void ( __cdecl *initflags )( char * ) = ( void ( __cdecl * )( char * ) )start;

	static const char *COMMANDS[] = {
		"qhull Qs Pp C-0 W1e-14 E1.0e-6", "qhull Qs QJ1e-12 C-0 Pp W1e-14 E1.0e-18", "qhull", "qhull ", "", "qhull -d -f -i -m -n -o -p -s -v",
		"qhull d v s", "qhull A-0.99 A0.5 A.7", "qhull C-0.1 C2 C.5", "qhull E0.1 V0.2 V-0.3 U0.4 U-1 W2 R0.001",
		"qhull H", "qhull H1", "qhull H1,2,3", "qhull H0.5,-2,1e3 Pp", "qhull H1;2",
		"qhull FaFAFcFCFdFDFFFi FIFmFnFNFoFOFpFPFQFsFSFtFvFVFx", "qhull FaAcCdDF", "qhull FiImnNoO FO FO", "qhull FpPQsStvVx", "qhull Fz Fa", "qhull Fazc s",
		"qhull Gachi Gnoprtv", "qhull GD2 GD1", "qhull GD", "qhull Gz Ga",
		"qhull Pd0 Pd1:0.5 PD2 PD0:-0.25", "qhull PgGop", "qhull PA10 PF0.5 PM3", "qhull PA PF PM", "qhull Pz Pg",
		"qhull QbB Qbb", "qhull Qb0:0B0:0", "qhull Qb1:0B1:0 Qb2:-1 QB2:1", "qhull Qb0 QB0 Qb1:0.5B1:2", "qhull Qb2:0B2:0B2:0", "qhull Qb0:0",
		"qhull QcfgimrsuvxzQ0", "qhull Qc Qf Qg Qi Qm Qr Qs Qu Qv Qx Qz", "qhull Q0123456789", "qhull Q1 Q2 Q3 Q4 Q5 Q6 Q7 Q8 Q9", "qhull Q12 Q25 Q31",
		"qhull QG3 QG4", "qhull QG-3", "qhull QG", "qhull QG-0", "qhull QV5 QV2", "qhull QV-5", "qhull QV", "qhull QJ", "qhull QJ0.01", "qhull QJ-1",
		"qhull QR5", "qhull QR-1", "qhull QR-7", "qhull QR0", "qhull QR", "qhull Qy Qs",
		"qhull T4", "qhull T-1", "qhull T0csv", "qhull Tz Tcs", "qhull TC3 TF100 TP2 TV5 TW0.5", "qhull TV-2 TR3 TM4", "qhull TC TF TP TV TW TR TM",
		"qhull TP-3 TP0", "qhull Ty Tv", "qhull TOx",
		"qhull  Qs\tPp Qx  ", "qhull -Qs --Pp", "qhull a b c", "qhull 1 2 ?", "qhull Q", "qhull F G P T", "qhull D S X",
		"qhull d Qbb Qc Qz Q12 T1", "qhull FA GD0 G Ga PG n", "qhull A E C H R V U W", "qhull A-x E-1 W-1 Cx" };
	// the library has its own C runtime, which expects a lock after the FILE
	static struct { FILE file; CRITICAL_SECTION lock; } stream;
	static char said[1 << 20];
	FILE *errors = &stream.file;
	InitializeCriticalSection( &stream.lock );
	errors->_base = errors->_ptr = said;
	errors->_cnt = sizeof( said );
	errors->_flag = _IOSTRG;
	errors->_file = -2;

	hull( 9, 20, 3 );
	static BYTE before[SIZE];
	memcpy( before, qh, SIZE );
	for ( int i = 0; i < (int)( sizeof( COMMANDS ) / sizeof( COMMANDS[0] ) ); i++ )
		for ( int out = 0; out < 2; out++ )
		{
			memcpy( qh, before, SIZE );
			*(FILE **)( qh + FERR ) = errors;
			*(FILE **)( qh + FOUT ) = out ? errors : NULL;
			char command[300];
			strcpy( command, COMMANDS[i] );
			char *from = errors->_ptr;
			initflags( command );
			printf( "%s run%d_%d [%s]", scene, i, out, COMMANDS[i] );
			for ( int j = 0; j < SIZE; j += 4 )
			{
				DWORD now = *(DWORD *)( qh + j );
				if ( now == *(DWORD *)( before + j ) || j == FOUT || j == FERR )
					continue;
				if ( j == NAME )
					printf( " %x:'%s'", j, now ? (char *)now : "" );
				else
					printf( " %x:%x", j, now );
			}
			printf( "\n%s said%d_%d %.*s\n", scene, i, out, (int)( errors->_ptr - from ), from );
		}
	memcpy( qh, before, SIZE );
#endif
}

// CCollisionEvent::ShouldSolvePenetration and CPhysicsNPCSolver, for a turret stuck in a prop
class Stuck : public Events
{
public:
	Stuck( World &world, IPhysicsObject *turret, IPhysicsObject *prop ) : w( world ), apart( 0 ), pass( false )
	{
		pair[0] = turret;
		pair[1] = prop;
		w.env->SetCollisionSolver( this );
	}
	int ShouldSolvePenetration( IPhysicsObject *a, IPhysicsObject *b, void *, void *, float )
	{
		if ( ( ( a == pair[0] && b == pair[1] ) || ( a == pair[1] && b == pair[0] ) ) &&
			!pair[1]->IsHinged() && !pair[1]->IsAttachedToConstraint( true ) && pair[1]->IsMoveable() )
			pass = true;
		return 1;
	}
	bool inside()
	{
		Vector at[2];
		QAngle angles[2];
		for ( int i = 0; i < 2; i++ )
			pair[i]->GetPosition( &at[i], &angles[i] );
		trace_t t;
		memset( &t, 0, sizeof( t ) );
		collision->TraceCollide( at[0], at[0], pair[0]->GetCollide(), angles[0], pair[1]->GetCollide(), at[1], angles[1], &t );
		return t.startsolid;
	}
	void collide( bool on )
	{
		blocked[0] = on ? NULL : pair[0];
		blocked[1] = on ? NULL : pair[1];
		pair[0]->RecheckCollisionFilter();
		pair[1]->RecheckCollisionFilter();
		print( on ? "collide_again" : "pass_through", (float)w.tick );
	}
	void step()
	{
		w.step();
		if ( pass && !blocked[0] )
		{
			collide( false );
			apart = 0;
		}
		else if ( blocked[0] )
		{
			apart = inside() ? 0 : apart + 1;
			if ( apart == 60 )
				collide( true );
		}
		pass = false;
	}

	World &w;
	IPhysicsObject *pair[2];
	int apart;
	bool pass;
};

// a turret stuck in a prop that each kind of joint ties to another object
static void jointed()
{
	static const char *NAMES[] = { "free", "hinge", "weld", "ballsocket", "ragdoll", "sliding", "rope", "own_part", "world" };
	for ( int i = 0; i < 9; i++ )
	{
		World w;
		w.floor();
		// the library does not count a joint to something fixed as one to another object
		IPhysicsObject *post = i == 8 ? w.still( Vector( -10, -60, 0 ), Vector( 10, 60, 120 ) ) :
			w.solid( "block", collision->BBoxToCollide( Vector( -10, -60, -60 ), Vector( 10, 60, 60 ) ), 3000, Vector( 0, 0, 60.2f ) );
		IPhysicsObject *prop = w.solid( NAMES[i], collision->BBoxToCollide( Vector( -50, -12, -12 ), Vector( 50, 12, 12 ) ), 60, Vector( 70, 0, 60 ) );
		IPhysicsObject *turret = w.box( "turret", 16, 40, Vector( 96, 3, 58 ), QAngle( 0, 20, 0 ) );
		prop->SetGameData( prop );
		turret->SetGameData( turret );
		// nor one inside a single entity
		post->SetGameData( i == 7 ? prop : post );

		Vector end( 15, 0, 60 );
		constraint_hingeparams_t hinge;
		constraint_fixedparams_t fixed;
		constraint_ballsocketparams_t socket;
		constraint_ragdollparams_t bones;
		constraint_slidingparams_t sliding;
		constraint_lengthparams_t length;
		switch ( i )
		{
		case 1:
			hinge.Defaults();
			hinge.worldPosition = end;
			hinge.worldAxisDirection.Init( 0, 0, 1 );
			w.env->CreateHingeConstraint( post, prop, NULL, hinge );
			break;
		case 2:
		case 7:
		case 8:
			fixed.Defaults();
			fixed.InitWithCurrentObjectState( post, prop );
			w.env->CreateFixedConstraint( post, prop, NULL, fixed );
			break;
		case 3:
			socket.Defaults();
			socket.InitWithCurrentObjectState( post, prop, end );
			w.env->CreateBallsocketConstraint( post, prop, NULL, socket );
			break;
		case 4:
			bones.Defaults();
			bones.constraintToReference[0][3] = 15;
			bones.constraintToReference[2][3] = 60;
			bones.constraintToAttached[0][3] = -55;
			for ( int axis = 0; axis < 3; axis++ )
				bones.axes[axis].SetAxisFriction( -40, 40, 2 );
			w.env->CreateRagdollConstraint( post, prop, NULL, bones );
			break;
		case 5:
			sliding.Defaults();
			sliding.InitWithCurrentObjectState( post, prop, Vector( 0, 0, 1 ) );
			sliding.limitMin = -20;
			sliding.limitMax = 20;
			w.env->CreateSlidingConstraint( post, prop, NULL, sliding );
			break;
		case 6:
			length.Defaults();
			length.InitWorldspace( post, prop, Vector( 0, 0, 115 ), Vector( 40, 0, 70 ), false );
			w.env->CreateLengthConstraint( post, prop, NULL, length );
			break;
		}
		float held[] = { prop->IsAttachedToConstraint( false ) ? 1.0f : 0.0f, prop->IsAttachedToConstraint( true ) ? 1.0f : 0.0f };
		print( "held", held, 2 );
		Stuck stuck( w, turret, prop );
		for ( int j = 0; j < 480; j++ )
			stuck.step();
		print( "still_inside", stuck.inside() ? 1.0f : 0.0f );
	}
}

struct Scene
{
	const char *name;
	void ( *play )();
};

static const Scene SCENES[] =
{
	{ "surfaces", surfaces }, { "parse", parse }, { "shapes", shapes }, { "traces", traces }, { "object_calls", object_calls },
	{ "drop", drop }, { "spin", spin }, { "stack", stack }, { "pile", pile }, { "slide", slide }, { "carry", carry },
	{ "controllers", controllers }, { "lift", lift }, { "player", player }, { "bridge", bridge }, { "penetrate", penetrate },
	{ "portal", portal }, { "ragdoll", ragdoll }, { "joints", joints }, { "free_limits", free_limits }, { "constraint_error", constraint_error },
	{ "water", water }, { "trigger", trigger }, { "hinged", hinged }, { "other_gravity", other_gravity },
	{ "packs", packs }, { "scales", scales }, { "terrain", terrain }, { "sweeps", sweeps }, { "edges", edges }, { "crowd", crowd },
	{ "teardown", teardown }, { "flags", flags }, { "jointed", jointed },
};

int main( int argc, char **argv )
{
#ifdef _WIN32
	HMODULE library = LoadLibraryA( argv[1] );
	CreateInterfaceFn factory = library ? (CreateInterfaceFn)GetProcAddress( library, "CreateInterface" ) : NULL;
#else
	void *library = dlopen( argv[1], RTLD_NOW );
	CreateInterfaceFn factory = library ? (CreateInterfaceFn)dlsym( library, "CreateInterface" ) : NULL;
#endif
	if ( !factory )
	{
		fprintf( stderr, "cannot load %s\n", argv[1] );
		return 2;
	}
	MathLib_Init( 2.2f, 2.2f, 0, 2 );
	physics = (IPhysics *)factory( VPHYSICS_INTERFACE_VERSION, NULL );
	collision = (IPhysicsCollision *)factory( VPHYSICS_COLLISION_INTERFACE_VERSION, NULL );
	props = (IPhysicsSurfaceProps *)factory( VPHYSICS_SURFACEPROPS_INTERFACE_VERSION, NULL );
	props->ParseSurfaceData( "surfaces.txt", SURFACES );
	for ( int i = 0; i < (int)( sizeof( SCENES ) / sizeof( SCENES[0] ) ); i++ )
	{
		bool wanted = argc == 2;
		for ( int j = 2; j < argc; j++ )
			wanted |= !strcmp( argv[j], SCENES[i].name );
		if ( !wanted )
			continue;
		scene = SCENES[i].name;
		SCENES[i].play();
		fflush( stdout );
	}
	fflush( stdout );
	_exit( 0 );
}
