#ifndef HK_PHYSICS_CONSTRAINT_SIMD_UTIL_H
#define HK_PHYSICS_CONSTRAINT_SIMD_UTIL_H

#include "mathlib/ssemath.h"

static const int32 ALIGN16 g_limit_enabled_mask[2][4] ALIGN16_POST = { { 0, 0, 0, 0 }, { ~0, ~0, ~0, ~0 } };
static const fltx4 g_simd_pi = { HK_PI, HK_PI, HK_PI, HK_PI };
static const fltx4 g_simd_two_pi = { 2.0f * HK_PI, 2.0f * HK_PI, 2.0f * HK_PI, 2.0f * HK_PI };
static const fltx4 g_simd_min_plane_scale = { 0.1f, 0.1f, 0.1f, 0.1f };
static const fltx4 g_simd_friction_tau = { 0.8f, 0.8f, 0.8f, 0.8f };

inline fltx4 hk_simd_load( const void *p )
{
	return LoadAlignedSIMD( (const float *)p );
}

inline fltx4 hk_simd_scalar( float f )
{
	return _mm_set_ss( f );
}

inline fltx4 hk_simd_rotate( const fltx4 *columns, const fltx4 &v )
{
	return AddSIMD( AddSIMD( MulSIMD( SplatZSIMD( v ), columns[2] ), MulSIMD( SplatYSIMD( v ), columns[1] ) ), MulSIMD( SplatXSIMD( v ), columns[0] ) );
}

inline fltx4 hk_simd_rotate_add( const fltx4 *columns, const fltx4 &v, const fltx4 &offset )
{
	return AddSIMD( AddSIMD( AddSIMD( MulSIMD( SplatZSIMD( v ), columns[2] ), offset ), MulSIMD( SplatYSIMD( v ), columns[1] ) ), MulSIMD( SplatXSIMD( v ), columns[0] ) );
}

inline fltx4 hk_simd_cross( const fltx4 a, const fltx4 b )
{
	fltx4 a1 = _mm_shuffle_ps( a, a, _MM_SHUFFLE( 0, 0, 2, 1 ) );
	fltx4 b1 = _mm_shuffle_ps( b, b, _MM_SHUFFLE( 0, 1, 0, 2 ) );
	fltx4 a2 = _mm_shuffle_ps( a, a, _MM_SHUFFLE( 0, 1, 0, 2 ) );
	fltx4 b2 = _mm_shuffle_ps( b, b, _MM_SHUFFLE( 0, 0, 2, 1 ) );
	return SubSIMD( MulSIMD( a1, b1 ), MulSIMD( a2, b2 ) );
}

inline const fltx4 *hk_simd_core_rows( const IVP_Core *core )
{
	return (const fltx4 *)const_cast<IVP_Core *>( core )->get_m_world_f_core_PSI();
}

inline fltx4 hk_simd_core_position( const IVP_Core *core )
{
	return hk_simd_core_rows( core )[3];
}

inline fltx4 &hk_simd_core_spin( IVP_Core *core )
{
	return *(fltx4 *)&core->rot_speed;
}

inline fltx4 &hk_simd_core_speed( IVP_Core *core )
{
	return *(fltx4 *)&core->speed;
}

inline fltx4 hk_simd_core_inv_masses( const IVP_Core *core )
{
	return hk_simd_load( core->get_inv_rot_inertia() );
}

class hk_Simd_Angular_Row
{
	public:
		enum State { NEEDS_SETUP, READY, SKIP };

		fltx4 setup( const fltx4 axis_ws, IVP_Core *core0, IVP_Core *core1 )
		{
			m_state = READY;
			fltx4 axis0 = hk_simd_rotate( hk_simd_core_rows( core0 ), axis_ws );
			fltx4 axis1 = hk_simd_rotate( hk_simd_core_rows( core1 ), NegSIMD( axis_ws ) );
			m_axis[0] = axis0;
			m_axis[1] = axis1;

			fltx4 velocity = Four_Zeros;
			fltx4 inv_mass = Four_Zeros;
			if ( !( core0->physical_unmoveable || core0->pinned ) )
			{
				velocity = Dot3SIMD( hk_simd_core_spin( core0 ), axis0 );
				fltx4 inv_inertia = MulSIMD( hk_simd_core_inv_masses( core0 ), axis0 );
				m_inv_inertia[0] = inv_inertia;
				inv_mass = Dot3SIMD( inv_inertia, axis0 );
			}
			else
			{
				m_inv_inertia[0] = Four_Zeros;
			}
			if ( !( core1->physical_unmoveable || core1->pinned ) )
			{
				velocity = AddSIMD( velocity, Dot3SIMD( hk_simd_core_spin( core1 ), axis1 ) );
				fltx4 inv_inertia = MulSIMD( hk_simd_core_inv_masses( core1 ), axis1 );
				m_inv_inertia[1] = inv_inertia;
				inv_mass = AddSIMD( inv_mass, Dot3SIMD( inv_inertia, axis1 ) );
			}
			else
			{
				m_inv_inertia[1] = Four_Zeros;
			}
			m_inv_virtual_mass = inv_mass;
			m_virtual_mass = AndSIMD( ReciprocalSIMD( inv_mass ), CmpGtSIMD( inv_mass, Four_Epsilons ) );
			return velocity;
		}

		inline fltx4 get_velocity( IVP_Core *core0, IVP_Core *core1 ) const
		{
			return AddSIMD( Dot3SIMD( hk_simd_core_spin( core0 ), m_axis[0] ), Dot3SIMD( hk_simd_core_spin( core1 ), m_axis[1] ) );
		}

		inline void apply_impulse( const fltx4 &impulse, IVP_Core *core0, IVP_Core *core1 ) const
		{
			fltx4 impulses = SplatXSIMD( impulse );
			hk_simd_core_spin( core0 ) = SetWToZeroSIMD( AddSIMD( MulSIMD( m_inv_inertia[0], impulses ), hk_simd_core_spin( core0 ) ) );
			hk_simd_core_spin( core1 ) = SetWToZeroSIMD( AddSIMD( MulSIMD( m_inv_inertia[1], impulses ), hk_simd_core_spin( core1 ) ) );
		}

		fltx4 m_axis[2];
		fltx4 m_inv_inertia[2];
		fltx4 m_inv_virtual_mass;
		fltx4 m_virtual_mass;
		fltx4 m_limit_mask;
		int m_state;
};

class hk_Simd_Limit_Util
{
	public:
	static void do_angular_limit(
		hk_PSI_Info &pi,
		hk_Simd_Angular_Row &row,
		hk_Rigid_Body *b0,
		const fltx4 &axis_ws,
		fltx4 alpha,
		hk_Rigid_Body *b1,
		hk_Constraint_Limit &limit,
		fltx4 factors )
	{
		IVP_Core *core0 = b0->get_core();
		IVP_Core *core1 = b1->get_core();
		fltx4 velocity;
		if ( row.m_state == hk_Simd_Angular_Row::READY )
		{
			velocity = row.get_velocity( core0, core1 );
		}
		else
		{
			if ( row.m_state == hk_Simd_Angular_Row::SKIP )
				return;
			velocity = row.setup( axis_ws, core0, core1 );
			row.m_limit_mask = LoadAlignedSIMD( g_limit_enabled_mask[ limit.m_limit_is_enabled & 1 ] );
		}

		fltx4 joint_friction = hk_simd_scalar( limit.m_joint_friction );
		fltx4 impulse = Four_Zeros;
		fltx4 ref_position = ReplicateX4( limit.m_ref_position );
		fltx4 desired_velocity = hk_simd_scalar( limit.m_desired_velocity );
		fltx4 delta_time = hk_simd_scalar( pi.get_delta_time() );
		fltx4 inv_delta_time = hk_simd_scalar( pi.get_inv_delta_time() );

		if ( limit.m_friction_is_enabled )
		{
			fltx4 d_alpha = SubSIMD( ref_position, alpha );
			fltx4 above = CmpGtSIMD( d_alpha, g_simd_pi );
			fltx4 below = CmpLtSIMD( d_alpha, NegSIMD( g_simd_pi ) );
			fltx4 wrap = MaskedAssign( above, g_simd_two_pi, MaskedAssign( below, NegSIMD( g_simd_two_pi ), Four_Zeros ) );
			alpha = AddSIMD( alpha, wrap );
			d_alpha = SubSIMD( d_alpha, wrap );

			fltx4 correction = MulSIMD( MulSIMD( MulSIMD( g_simd_friction_tau, factors ), d_alpha ), inv_delta_time );
			correction = SubSIMD( correction, MulSIMD( SplatYSIMD( factors ), velocity ) );
			impulse = MulSIMD( correction, row.m_virtual_mass );

			fltx4 max_impulse = MulSIMD( SplatXSIMD( joint_friction ), delta_time );
			fltx4 factor = MulSIMD( AbsSIMD( ReciprocalSIMD( impulse ) ), max_impulse );
			factor = MaskedAssign( CmpLtSIMD( factor, Four_Ones ), factor, Four_Ones );
			impulse = MulSIMD( factor, impulse );

			fltx4 next_position = AddSIMD( MulSIMD( SplatXSIMD( desired_velocity ), delta_time ), ref_position );
			next_position = SubSIMD( next_position, SubSIMD( d_alpha, MulSIMD( factor, d_alpha ) ) );
			_mm_store_ss( &limit.m_ref_position, SetXSIMD( ref_position, next_position ) );
		}

		fltx4 limit_tau = hk_simd_scalar( limit.m_limit_tau );
		fltx4 limit_max = hk_simd_scalar( limit.m_limit_max );
		fltx4 limit_min = hk_simd_scalar( limit.m_limit_min );
		fltx4 next_alpha = AddSIMD( MulSIMD( AddSIMD( MulSIMD( row.m_inv_virtual_mass, impulse ), velocity ), delta_time ), alpha );
		fltx4 stiffness = MulSIMD( MulSIMD( SplatXSIMD( limit_tau ), factors ), MulSIMD( row.m_virtual_mass, inv_delta_time ) );
		fltx4 below_min = MinSIMD( MulSIMD( SubSIMD( next_alpha, SplatXSIMD( limit_min ) ), stiffness ), Four_Zeros );
		fltx4 above_max = MaxSIMD( MulSIMD( SubSIMD( next_alpha, SplatXSIMD( limit_max ) ), stiffness ), Four_Zeros );
		impulse = SubSIMD( impulse, AndSIMD( AddSIMD( below_min, above_max ), row.m_limit_mask ) );
		row.apply_impulse( impulse, core0, core1 );
	}

	static void do_angular_plane_limit(
		hk_PSI_Info &pi,
		hk_Simd_Angular_Row &row,
		hk_Rigid_Body *b0,
		hk_Rigid_Body *b1,
		const fltx4 &axis_ws,
		const fltx4 &plane_normal_ws,
		const fltx4 &alpha,
		hk_Constraint_Limit &limit,
		const fltx4 &factors )
	{
		IVP_Core *core0 = b0->get_core();
		IVP_Core *core1 = b1->get_core();
		fltx4 velocity;
		if ( row.m_state == hk_Simd_Angular_Row::READY )
		{
			velocity = row.get_velocity( core0, core1 );
		}
		else
		{
			if ( row.m_state == hk_Simd_Angular_Row::SKIP )
				return;

			fltx4 cross = hk_simd_cross( axis_ws, plane_normal_ws );
			fltx4 square_length = Dot4SIMD( cross, cross );
			if ( IsAllGreaterThan( square_length, Four_Epsilons ) )
			{
				fltx4 scale = MaxSIMD( MulSIMD( ReciprocalSqrtSIMD( square_length ), g_simd_min_plane_scale ), Four_Ones );
				velocity = row.setup( MulSIMD( scale, cross ), core0, core1 );
				row.m_limit_mask = LoadAlignedSIMD( g_limit_enabled_mask[ limit.m_limit_is_enabled & 1 ] );
			}
			else
			{
				row.m_state = hk_Simd_Angular_Row::SKIP;
				return;
			}
		}

		fltx4 impulse = Four_Zeros;
		fltx4 desired_velocity = hk_simd_scalar( limit.m_desired_velocity );
		fltx4 ref_position = ReplicateX4( limit.m_ref_position );
		fltx4 joint_friction = hk_simd_scalar( limit.m_joint_friction );
		fltx4 delta_time = hk_simd_scalar( pi.get_delta_time() );
		fltx4 inv_delta_time = hk_simd_scalar( pi.get_inv_delta_time() );

		if ( limit.m_friction_is_enabled )
		{
			fltx4 d_alpha = SubSIMD( alpha, ref_position );

			fltx4 f = factors;
			fltx4 correction = MulSIMD( MulSIMD( MulSIMD( f, g_simd_friction_tau ), d_alpha ), inv_delta_time );
			correction = SubSIMD( correction, MulSIMD( SplatYSIMD( f ), velocity ) );
			impulse = MaxSIMD( MulSIMD( correction, row.m_virtual_mass ), Four_Epsilons );

			fltx4 max_impulse = MulSIMD( SplatXSIMD( joint_friction ), delta_time );
			fltx4 factor = MinSIMD( Four_Ones, MulSIMD( ReciprocalSIMD( AbsSIMD( impulse ) ), max_impulse ) );
			impulse = MulSIMD( factor, impulse );

			fltx4 next_position = AddSIMD( MulSIMD( SplatXSIMD( desired_velocity ), delta_time ), ref_position );
			next_position = AddSIMD( next_position, SubSIMD( d_alpha, MulSIMD( factor, d_alpha ) ) );
			_mm_store_ss( &limit.m_ref_position, SetXSIMD( ref_position, next_position ) );
		}

		fltx4 limit_tau = hk_simd_scalar( limit.m_limit_tau );
		fltx4 limit_max = hk_simd_scalar( limit.m_limit_max );
		fltx4 limit_min = hk_simd_scalar( limit.m_limit_min );
		fltx4 next_alpha = SubSIMD( alpha, MulSIMD( AddSIMD( MulSIMD( row.m_inv_virtual_mass, impulse ), velocity ), delta_time ) );
		fltx4 stiffness = MulSIMD( MulSIMD( SplatXSIMD( limit_tau ), factors ), MulSIMD( row.m_virtual_mass, inv_delta_time ) );
		fltx4 below_min = MinSIMD( MulSIMD( SubSIMD( next_alpha, SplatXSIMD( limit_min ) ), stiffness ), Four_Zeros );
		fltx4 above_max = MaxSIMD( MulSIMD( SubSIMD( next_alpha, SplatXSIMD( limit_max ) ), stiffness ), Four_Zeros );
		impulse = AddSIMD( AndSIMD( AddSIMD( below_min, above_max ), row.m_limit_mask ), impulse );
		row.apply_impulse( impulse, core0, core1 );
	}
};

#endif /* HK_PHYSICS_CONSTRAINT_SIMD_UTIL_H */
