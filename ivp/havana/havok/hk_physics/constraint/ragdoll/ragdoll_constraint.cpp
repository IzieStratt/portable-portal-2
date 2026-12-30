
#include <hk_physics/physics.h>
#include <hk_physics/simunit/psi_info.h>
#include <hk_physics/constraint/ragdoll/ragdoll_constraint.h>
#include <hk_physics/constraint/ragdoll/ragdoll_constraint_bp.h>
#include <hk_physics/core/vm_query_builder/vm_query_builder.h>

#include <hk_math/densematrix_util.h>
#include <hk_math/dense_vector.h>
#include <hk_math/eulerangles.h>
#include <hk_math/quaternion/quaternion_util.h>

#include <hk_physics/constraint/util/constraint_simd_util.h>
#include <hk_physics/constraint/local_constraint_system/local_constraint_system.h>

// IVP_EXPORT_PUBLIC

#ifdef HK_ARCH_PPC
#include <stddef.h> // for size_t
#endif



static fltx4 g_simd_atan_a = { 0.16591105f, 0.16591105f, 0.16591105f, 0.16591105f };
static fltx4 g_simd_atan_b = { -0.33080792f, -0.33080792f, -0.33080792f, -0.33080792f };
static fltx4 g_simd_atan_c = { 0.9999531f, 0.9999531f, 0.9999531f, 0.9999531f };
static fltx4 g_simd_atan_pi = { HK_PI, HK_PI, HK_PI, HK_PI };
static fltx4 g_simd_atan_half_pi = { HK_PI_2, HK_PI_2, HK_PI_2, HK_PI_2 };
static fltx4 g_simd_atan_quarter_pi = { HK_PI * 0.25f, HK_PI * 0.25f, HK_PI * 0.25f, HK_PI * 0.25f };
static fltx4 g_simd_half_length = { 1.0f, 1.0f, 1.0f, 0.5f };

class hk_Simd_Matrix3
{
	public:
		void add_to_diagonal( const fltx4 &value );

		fltx4 m_columns[3];
};

void hk_Simd_Matrix3::add_to_diagonal( const fltx4 &value )
{
	m_columns[0] = SetXSIMD( m_columns[0], AddSIMD( value, m_columns[0] ) );
	m_columns[1] = SetYSIMD( m_columns[1], AddSIMD( value, m_columns[1] ) );
	m_columns[2] = SetZSIMD( m_columns[2], AddSIMD( value, m_columns[2] ) );
}

class hk_Simd_Transform
{
	public:
		hk_Simd_Transform() {}

		fltx4 m_columns[4];
};

static inline fltx4 hk_simd_cross_xyz( const fltx4 &a, const fltx4 &b )
{
	fltx4 a1 = _mm_shuffle_ps( a, a, _MM_SHUFFLE( 0, 0, 2, 1 ) );
	fltx4 b1 = _mm_shuffle_ps( b, b, _MM_SHUFFLE( 1, 1, 0, 2 ) );
	fltx4 a2 = _mm_shuffle_ps( a, a, _MM_SHUFFLE( 1, 1, 0, 2 ) );
	fltx4 b2 = _mm_shuffle_ps( b, b, _MM_SHUFFLE( 0, 0, 2, 1 ) );
	return SubSIMD( MulSIMD( a1, b1 ), MulSIMD( a2, b2 ) );
}

static hk_Simd_Matrix3 hk_simd_inverse( const hk_Simd_Matrix3 &m )
{
	hk_Simd_Matrix3 out;
	fltx4 ab = hk_simd_cross_xyz( m.m_columns[0], m.m_columns[1] );
	fltx4 bc = hk_simd_cross_xyz( m.m_columns[1], m.m_columns[2] );
	fltx4 ca = hk_simd_cross_xyz( m.m_columns[2], m.m_columns[0] );
	fltx4 inv_det = ReciprocalSIMD( Dot3SIMD( m.m_columns[2], ab ) );
	out.m_columns[0] = MulSIMD( bc, inv_det );
	out.m_columns[1] = MulSIMD( ca, inv_det );
	out.m_columns[2] = MulSIMD( ab, inv_det );
	return out;
}

static hk_Simd_Transform hk_simd_get_transform( hk_Rigid_Body *body )
{
	const fltx4 *rows = hk_simd_core_rows( body->get_core() );
	fltx4 x = rows[0];
	fltx4 y = rows[1];
	fltx4 z = rows[2];
	fltx4 w = Four_Zeros;
	TransposeSIMD( x, y, z, w );

	hk_Simd_Transform out;
	out.m_columns[0] = x;
	out.m_columns[1] = y;
	out.m_columns[2] = z;
	out.m_columns[3] = rows[3];
	if ( !body->flags.shift_core_f_object_is_zero )
	{
		out.m_columns[3] = hk_simd_rotate_add( out.m_columns, LoadUnalignedSIMD( &body->get_shift_core_f_object()->k[0] ), out.m_columns[3] );
	}
	return out;
}

class hk_Simd_Linear_Rows
{
	public:
		fltx4 get_velocity( IVP_Core *core0, IVP_Core *core1 )
		{
			fltx4 spin1 = hk_simd_core_spin( core1 );
			fltx4 velocity1 = NegSIMD( hk_simd_core_speed( core1 ) );
			velocity1 = AddSIMD( velocity1, MulSIMD( SplatZSIMD( spin1 ), m_angular[1].m_columns[2] ) );
			velocity1 = AddSIMD( velocity1, MulSIMD( SplatYSIMD( spin1 ), m_angular[1].m_columns[1] ) );
			velocity1 = AddSIMD( velocity1, MulSIMD( SplatXSIMD( spin1 ), m_angular[1].m_columns[0] ) );
			fltx4 velocity0 = hk_simd_rotate_add( m_angular[0].m_columns, hk_simd_core_spin( core0 ), hk_simd_core_speed( core0 ) );
			return AddSIMD( velocity1, velocity0 );
		}

		void apply_impulse( fltx4 impulse, IVP_Core *core0, IVP_Core *core1 )
		{
			if ( !( core0->physical_unmoveable || core0->pinned ) )
			{
				fltx4 inv_masses = hk_simd_core_inv_masses( core0 );
				hk_simd_core_spin( core0 ) = SetWToZeroSIMD( AddSIMD( hk_simd_rotate( m_inv_inertia[0].m_columns, impulse ), hk_simd_core_spin( core0 ) ) );
				hk_simd_core_speed( core0 ) = SetWToZeroSIMD( AddSIMD( MulSIMD( SplatWSIMD( inv_masses ), impulse ), hk_simd_core_speed( core0 ) ) );
			}
			if ( !( core1->physical_unmoveable || core1->pinned ) )
			{
				fltx4 inv_masses = hk_simd_core_inv_masses( core1 );
				hk_simd_core_spin( core1 ) = SetWToZeroSIMD( AddSIMD( hk_simd_rotate( m_inv_inertia[1].m_columns, impulse ), hk_simd_core_spin( core1 ) ) );
				hk_simd_core_speed( core1 ) = SetWToZeroSIMD( AddSIMD( MulSIMD( SplatWSIMD( inv_masses ), NegSIMD( impulse ) ), hk_simd_core_speed( core1 ) ) );
			}
		}

		fltx4 setup( fltx4 pos0, fltx4 pos1, IVP_Core *core0, IVP_Core *core1 )
		{
			hk_Simd_Matrix3 inv_mass;
			inv_mass.m_columns[0] = inv_mass.m_columns[1] = inv_mass.m_columns[2] = Four_Zeros;

			setup_body( 0, pos0, core0, inv_mass, false );
			setup_body( 1, pos1, core1, inv_mass, true );
			m_mass = hk_simd_inverse( inv_mass );

			fltx4 velocity = SubSIMD( hk_simd_rotate_add( m_angular[0].m_columns, hk_simd_core_spin( core0 ), hk_simd_core_speed( core0 ) ), hk_simd_core_speed( core1 ) );
			return hk_simd_rotate_add( m_angular[1].m_columns, hk_simd_core_spin( core1 ), velocity );
		}

		hk_Simd_Matrix3 m_angular[2];
		hk_Simd_Matrix3 m_inv_inertia[2];
		hk_Simd_Matrix3 m_mass;

	private:
		FORCEINLINE void setup_body( int i, const fltx4 &pos, IVP_Core *core, hk_Simd_Matrix3 &inv_mass, bool negate )
		{
			if ( core->physical_unmoveable | core->pinned )
			{
				m_inv_inertia[i].m_columns[0] = m_inv_inertia[i].m_columns[1] = m_inv_inertia[i].m_columns[2] = Four_Zeros;
				m_angular[i].m_columns[0] = m_angular[i].m_columns[1] = m_angular[i].m_columns[2] = Four_Zeros;
				return;
			}
			const fltx4 *rows = hk_simd_core_rows( core );
			fltx4 row0 = rows[0];
			fltx4 row1 = rows[1];
			fltx4 row2 = rows[2];
			fltx4 pos_x = SplatXSIMD( pos );
			fltx4 pos_y = SplatYSIMD( pos );
			fltx4 pos_z = SplatZSIMD( pos );
			fltx4 x, y, z;
			if ( negate )
			{
				x = SubSIMD( MulSIMD( row2, pos_y ), MulSIMD( row1, pos_z ) );
				y = SubSIMD( MulSIMD( row0, pos_z ), MulSIMD( row2, pos_x ) );
				z = SubSIMD( MulSIMD( row1, pos_x ), MulSIMD( row0, pos_y ) );
			}
			else
			{
				x = SubSIMD( MulSIMD( row1, pos_z ), MulSIMD( row2, pos_y ) );
				y = SubSIMD( MulSIMD( row2, pos_x ), MulSIMD( row0, pos_z ) );
				z = SubSIMD( MulSIMD( row0, pos_y ), MulSIMD( row1, pos_x ) );
			}
			fltx4 tx = x, ty = y, tz = z;
			fltx4 w = Four_Zeros;
			TransposeSIMD( tx, ty, tz, w );
			hk_Simd_Matrix3 angular;
			angular.m_columns[0] = tx;
			angular.m_columns[1] = ty;
			angular.m_columns[2] = tz;

			fltx4 inv_masses = hk_simd_core_inv_masses( core );
			hk_Simd_Matrix3 inv_inertia;
			inv_inertia.m_columns[0] = MulSIMD( inv_masses, x );
			inv_inertia.m_columns[1] = MulSIMD( inv_masses, y );
			inv_inertia.m_columns[2] = MulSIMD( inv_masses, z );

			inv_mass.m_columns[0] = hk_simd_rotate_add( angular.m_columns, inv_inertia.m_columns[0], inv_mass.m_columns[0] );
			inv_mass.m_columns[1] = hk_simd_rotate_add( angular.m_columns, inv_inertia.m_columns[1], inv_mass.m_columns[1] );
			inv_mass.m_columns[2] = hk_simd_rotate_add( angular.m_columns, inv_inertia.m_columns[2], inv_mass.m_columns[2] );
			inv_mass.add_to_diagonal( SplatWSIMD( inv_masses ) );
			m_angular[i] = angular;
			m_inv_inertia[i] = inv_inertia;
		}
};

class hk_Ragdoll_Constraint_Work
{
	public:
		inline void reset()
		{
			m_angular[0].m_state = hk_Simd_Angular_Row::NEEDS_SETUP;
			m_angular[1].m_state = hk_Simd_Angular_Row::NEEDS_SETUP;
			m_angular[2].m_state = hk_Simd_Angular_Row::NEEDS_SETUP;
		}

		fltx4 dir;
		hk_Simd_Linear_Rows m_linear;

		fltx4 joint_angles;
		fltx4 twist_axis_ws;
		fltx4 twist_axis_Ref_ws;
		fltx4 twist_axis_Att_ws;
		fltx4 plane_Axis_Ref_ws;

		hk_Simd_Angular_Row m_angular[3];
		fltx4 m_factors;
};


/****************************************************************
 * Constructors
 */

void hk_Ragdoll_Constraint::init_constraint(const void* vbp)
{
	const hk_Ragdoll_Constraint_BP* bp = static_cast<const hk_Ragdoll_Constraint_BP*>(vbp);
	this->init_ragdoll_constraint(bp);
}

void hk_Ragdoll_Constraint::init_ragdoll_constraint(const hk_Ragdoll_Constraint_BP *bp, hk_Local_Constraint_System *sys)
{
	m_transform_os_ks[0]	= bp->m_transform_os_ks[0];
	m_transform_os_ks[1]	= bp->m_transform_os_ks[1];

	m_tau					= bp->m_tau;
	m_strength				= bp->m_strength;
	m_constrainTranslation  = bp->m_constrainTranslation;

	m_axisMap[0] = bp->m_axisMap[0];
	m_axisMap[1] = bp->m_axisMap[1];
	m_axisMap[2] = bp->m_axisMap[2];

	for(int i=0; i<3; i++)
	{
		m_limits[i].init_angular_limit(bp->m_limits[i]);
	}

	// check for unsymmetric cone limits
	hk_real center_cone = (bp->m_limits[HK_LIMIT_CONE].m_limit_max  + bp->m_limits[HK_LIMIT_CONE].m_limit_min) * 0.5f;
	hk_real diff_cone   =  bp->m_limits[HK_LIMIT_CONE].m_limit_max  - bp->m_limits[HK_LIMIT_CONE].m_limit_min;

	if ( hk_Math::fabs( center_cone ) > 0.001f ){
		m_transform_os_ks[0].rotate( 2, center_cone);
	}
	m_limits[HK_LIMIT_CONE].m_limit_min = hk_Math::cos(0.5f * diff_cone);
	m_limits[HK_LIMIT_CONE].m_limit_max = 100.0f;


	m_limits[HK_LIMIT_PLANES].m_limit_min = -hk_Math::sin( bp->m_limits[HK_LIMIT_PLANES].m_limit_max );
	m_limits[HK_LIMIT_PLANES].m_limit_max = -hk_Math::sin( bp->m_limits[HK_LIMIT_PLANES].m_limit_min );
	// note: the max min and directions are reversed !!!!!!!!!
	m_inputLimits[0] = bp->m_limits[0];
	m_inputLimits[1] = bp->m_limits[1];
	m_inputLimits[2] = bp->m_limits[2];
}

void hk_Ragdoll_Constraint::write_to_blueprint( hk_Ragdoll_Constraint_BP *bp )
{
	bp->m_transform_os_ks[0] = m_transform_os_ks[0];
	bp->m_transform_os_ks[1] = m_transform_os_ks[1];
	hk_Rotation rotation_0 = m_transform_os_ks[0];
	hk_Rotation rotation_1 = m_transform_os_ks[1];
	bp->m_transform_os_ks[0].get_column( m_axisMap[0] ) = rotation_0.get_column(0);
	bp->m_transform_os_ks[1].get_column( m_axisMap[0] ) = rotation_1.get_column(0);
	bp->m_transform_os_ks[0].get_column( m_axisMap[2] ) = rotation_0.get_column(1);
	bp->m_transform_os_ks[1].get_column( m_axisMap[2] ) = rotation_1.get_column(1);
	bp->m_transform_os_ks[0].get_column( m_axisMap[1] ) = rotation_0.get_column(2);
	bp->m_transform_os_ks[1].get_column( m_axisMap[1] ) = rotation_1.get_column(2);
	bp->m_limits[0] = m_inputLimits[0];
	bp->m_limits[0].m_limit_min = -m_inputLimits[0].m_limit_max;
	bp->m_limits[0].m_limit_max = -m_inputLimits[0].m_limit_min;
	bp->m_limits[1] = m_inputLimits[1];
	bp->m_limits[2] = m_inputLimits[2];
	bp->m_strength = m_strength;
	bp->m_tau = m_tau;
	bp->m_constrainTranslation = m_constrainTranslation;
	bp->m_axisMap[0] = m_axisMap[0];
	bp->m_axisMap[1] = m_axisMap[1];
	bp->m_axisMap[2] = m_axisMap[2];

}


hk_Ragdoll_Constraint::hk_Ragdoll_Constraint(
		hk_Environment *env,
		const hk_Ragdoll_Constraint_BP *bp,
		hk_Rigid_Body* a,
		hk_Rigid_Body* b )
	: hk_Constraint( env, a, b, HK_PRIORITY_LOCAL_CONSTRAINT)
{	
	init_ragdoll_constraint(bp, HK_NULL);
}


hk_Ragdoll_Constraint::hk_Ragdoll_Constraint( 
		hk_Local_Constraint_System* constraint_system,
		const hk_Ragdoll_Constraint_BP* bp,
		hk_Rigid_Body* a ,
		hk_Rigid_Body* b )
	: hk_Constraint( constraint_system, a, b,
			HK_PRIORITY_LOCAL_CONSTRAINT,
			HK_NEXT_MULTIPLE_OF(16,sizeof(hk_Ragdoll_Constraint_Work)))
{
	init_ragdoll_constraint(bp, constraint_system);
}


int hk_Ragdoll_Constraint::get_vmq_storage_size()
{
	return HK_NEXT_MULTIPLE_OF(16, sizeof(hk_Ragdoll_Constraint_Work));
}

/********************************************************************************
 * Common function between setup_ang_step and step_constraint
 */

void hk_Ragdoll_Constraint::apply_angular_part( hk_PSI_Info &pi, hk_Ragdoll_Constraint_Work& work )
{
	hk_Rigid_Body* b0 = get_rigid_body(0);
	hk_Rigid_Body* b1 = get_rigid_body(1);
	fltx4 factors = work.m_factors;

	hk_Simd_Limit_Util::do_angular_limit( pi, work.m_angular[0], b0, work.twist_axis_ws, SplatXSIMD( work.joint_angles ), b1,
		m_limits[ HK_LIMIT_TWIST ], MulSIMD( SplatWSIMD( factors ), factors ) );
	hk_Simd_Limit_Util::do_angular_plane_limit( pi, work.m_angular[1], b0, b1, work.twist_axis_Att_ws, work.plane_Axis_Ref_ws,
		SplatZSIMD( work.joint_angles ), m_limits[ HK_LIMIT_PLANES ], factors );
	hk_Simd_Limit_Util::do_angular_plane_limit( pi, work.m_angular[2], b0, b1, work.twist_axis_Att_ws, work.twist_axis_Ref_ws,
		SplatYSIMD( work.joint_angles ), m_limits[ HK_LIMIT_CONE ], factors );
}

static fltx4 hk_simd_atan2( fltx4 y, fltx4 x )
{
	fltx4 sign_mask = LoadAlignedSIMD( g_SIMD_signmask );
	fltx4 abs_x = AndNotSIMD( sign_mask, x );
	fltx4 abs_y = AndNotSIMD( sign_mask, y );

	fltx4 swap = CmpGtSIMD( abs_y, abs_x );
	fltx4 larger = MaskedAssign( swap, abs_y, abs_x );
	fltx4 valid = CmpGtSIMD( larger, Four_Epsilons );
	fltx4 ratio = AndSIMD( MulSIMD( ReciprocalSIMD( larger ), MaskedAssign( swap, abs_x, abs_y ) ), valid );

	fltx4 shifted_ratio = MulSIMD( ReciprocalSIMD( AddSIMD( abs_y, abs_x ) ), SubSIMD( abs_y, abs_x ) );
	fltx4 use_shifted = AndSIMD( CmpLtSIMD( AndNotSIMD( sign_mask, shifted_ratio ), ratio ), valid );
	fltx4 t = MaskedAssign( use_shifted, shifted_ratio, ratio );
	fltx4 t2 = MulSIMD( t, t );
	fltx4 angle = MulSIMD( AddSIMD( MulSIMD( AddSIMD( MulSIMD( g_simd_atan_a, t2 ), g_simd_atan_b ), t2 ), g_simd_atan_c ), t );

	fltx4 result = MaskedAssign( swap, SubSIMD( g_simd_atan_half_pi, angle ), angle );
	result = MaskedAssign( use_shifted, AddSIMD( angle, g_simd_atan_quarter_pi ), result );

	fltx4 result_sign = AndSIMD( XorSIMD( y, x ), sign_mask );
	fltx4 signed_pi = OrSIMD( AndSIMD( sign_mask, y ), g_simd_atan_pi );
	fltx4 negative_x = CmpLtSIMD( x, Four_Zeros );
	return AddSIMD( XorSIMD( result, result_sign ), AndSIMD( signed_pi, negative_x ) );
}

/********************************************************************************
 * SETUP AND STEP
 */

int	hk_Ragdoll_Constraint::setup_and_step_constraint(
		hk_PSI_Info& pi, void *mem,
		hk_real tau_factor, hk_real strength_factor )
{
	hk_Ragdoll_Constraint_Work& work = *(hk_Ragdoll_Constraint_Work *)mem;
	work.reset();

	hk_Rigid_Body* b0 = get_rigid_body(0);
	hk_Rigid_Body* b1 = get_rigid_body(1);
	IVP_Core *core0 = b0->get_core();
	IVP_Core *core1 = b1->get_core();

	fltx4 factors;
	SubFloat( factors, 0 ) = tau_factor;
	SubFloat( factors, 1 ) = strength_factor;

	hk_Simd_Transform t0 = hk_simd_get_transform( b0 );
	hk_Simd_Transform t1 = hk_simd_get_transform( b1 );

	fltx4 twist_axis_Ref_ws = hk_simd_rotate( t0.m_columns, SetWToZeroSIMD( hk_simd_load( &m_transform_os_ks[0].get_column(0) ) ) );
	fltx4 plane_Axis_Ref_ws = hk_simd_rotate( t0.m_columns, SetWToZeroSIMD( hk_simd_load( &m_transform_os_ks[0].get_column(2) ) ) );
	fltx4 twist_axis_Att_ws = hk_simd_rotate( t1.m_columns, SetWToZeroSIMD( hk_simd_load( &m_transform_os_ks[1].get_column(0) ) ) );
	fltx4 twist_axis_ws = AddSIMD( twist_axis_Att_ws, twist_axis_Ref_ws );
	fltx4 square_length = Dot3SIMD( twist_axis_ws, twist_axis_ws );
	work.twist_axis_Ref_ws = twist_axis_Ref_ws;
	work.plane_Axis_Ref_ws = plane_Axis_Ref_ws;
	work.twist_axis_Att_ws = twist_axis_Att_ws;

	fltx4 mask_w = LoadAlignedSIMD( g_SIMD_ComponentMask[3] );
	twist_axis_ws = MulSIMD( MulSIMD( ReciprocalSqrtSIMD( square_length ), g_simd_half_length ), MaskedAssign( mask_w, square_length, twist_axis_ws ) );
	factors = MaskedAssign( mask_w, twist_axis_ws, factors );

	fltx4 perp_y = Normalized3SIMD( hk_simd_cross( twist_axis_ws, plane_Axis_Ref_ws ) );
	work.twist_axis_ws = twist_axis_ws;
	work.m_factors = factors;
	fltx4 perp_axis_Att_ws = hk_simd_rotate( t1.m_columns, hk_simd_load( &m_transform_os_ks[1].get_column(2) ) );
	fltx4 perp_z = hk_simd_cross( perp_y, twist_axis_ws );

	fltx4 cos_twist = Dot3SIMD( perp_z, perp_axis_Att_ws );
	fltx4 sin_twist = Dot3SIMD( perp_y, perp_axis_Att_ws );
	fltx4 cone = Dot3SIMD( twist_axis_Att_ws, twist_axis_Ref_ws );
	fltx4 plane = Dot3SIMD( twist_axis_Att_ws, plane_Axis_Ref_ws );
	work.joint_angles = SetXSIMD( SetZSIMD( cone, plane ), NegSIMD( hk_simd_atan2( sin_twist, cos_twist ) ) );

	this->apply_angular_part( pi, work );

	if ( m_constrainTranslation )
	{
		fltx4 pos0 = hk_simd_rotate_add( t0.m_columns, hk_simd_load( &m_transform_os_ks[0].get_translation() ), t0.m_columns[3] );
		fltx4 pos1 = hk_simd_rotate_add( t1.m_columns, hk_simd_load( &m_transform_os_ks[1].get_translation() ), t1.m_columns[3] );
		fltx4 dir = SubSIMD( pos1, pos0 );
		work.dir = dir;

		hk_Local_Constraint_System *lcs = get_constraint_system();
		if ( lcs )
			lcs->report_square_error( Dot3SIMD( dir, dir ) );

		fltx4 velocity = work.m_linear.setup( SubSIMD( pos0, hk_simd_core_position( core0 ) ), SubSIMD( pos1, hk_simd_core_position( core1 ) ), core0, core1 );

		fltx4 tau = SplatXSIMD( MulSIMD( MulSIMD( hk_simd_scalar( m_tau ), factors ), hk_simd_scalar( pi.get_inv_delta_time() ) ) );
		fltx4 damp = MulSIMD( ReplicateX4( m_strength ), SplatYSIMD( factors ) );
		fltx4 delta = AddSIMD( SubSIMD( Four_Zeros, MulSIMD( damp, velocity ) ), MulSIMD( tau, dir ) );
		work.m_linear.apply_impulse( hk_simd_rotate( work.m_linear.m_mass.m_columns, delta ), core0, core1 );
	}

	return HK_NEXT_MULTIPLE_OF(16, sizeof(hk_Ragdoll_Constraint_Work));
}

void hk_Ragdoll_Constraint::step_constraint( hk_PSI_Info& pi, void *mem, hk_real tau_factor, hk_real strength_factor )
{
	hk_Ragdoll_Constraint_Work& work = *(hk_Ragdoll_Constraint_Work*)mem;
	IVP_Core *core0 = get_rigid_body(0)->get_core();
	IVP_Core *core1 = get_rigid_body(1)->get_core();

	fltx4 factors;
	SubFloat( factors, 0 ) = tau_factor;
	SubFloat( factors, 1 ) = strength_factor;
	SubFloat( factors, 2 ) = 1e20f;
	SubFloat( factors, 3 ) = 0.0f;
	factors = MaskedAssign( LoadAlignedSIMD( g_SIMD_ComponentMask[3] ), work.twist_axis_ws, factors );
	work.m_factors = factors;

	this->apply_angular_part( pi, work );

	if ( m_constrainTranslation )
	{
		fltx4 velocity = work.m_linear.get_velocity( core0, core1 );

		fltx4 tau = SplatXSIMD( MulSIMD( MulSIMD( hk_simd_scalar( m_tau ), factors ), hk_simd_scalar( pi.get_inv_delta_time() ) ) );
		fltx4 damp = MulSIMD( ReplicateX4( m_strength ), SplatYSIMD( factors ) );
		fltx4 delta = SubSIMD( MulSIMD( SetWToZeroSIMD( work.dir ), tau ), MulSIMD( damp, velocity ) );
		work.m_linear.apply_impulse( hk_simd_rotate( work.m_linear.m_mass.m_columns, delta ), get_rigid_body(0)->get_core(), get_rigid_body(1)->get_core() );
	}
}

void hk_Ragdoll_Constraint::apply_effector_PSI(
		hk_PSI_Info& pi)
{
	hk_Ragdoll_Constraint_Work work_mem;
	hk_Ragdoll_Constraint::setup_and_step_constraint( pi,(void *)&work_mem, 1.0f, 1.0f );
}

// HAVOK DO NOT EDIT

void hk_Ragdoll_Constraint::update_friction(hk_real max_angular_impulse)
{
	for (int i = 0; i < 3; i++)
	{
		m_limits[i].set_friction(max_angular_impulse);
		m_inputLimits[i].set_friction(max_angular_impulse);
	}
}

void hk_Ragdoll_Constraint::update_transforms(const hk_Transform& os_ks_0, const hk_Transform& os_ks_1)
{
	m_transform_os_ks[0].get_column(0) = os_ks_0.get_column(m_axisMap[0]);
	m_transform_os_ks[1].get_column(0) = os_ks_1.get_column(m_axisMap[0]);

	m_transform_os_ks[0].get_column(1) = os_ks_0.get_column(m_axisMap[2]);
	m_transform_os_ks[1].get_column(1) = os_ks_1.get_column(m_axisMap[2]);

	m_transform_os_ks[0].get_column(2) = os_ks_0.get_column(m_axisMap[1]);
	m_transform_os_ks[1].get_column(2) = os_ks_1.get_column(m_axisMap[1]);
}
