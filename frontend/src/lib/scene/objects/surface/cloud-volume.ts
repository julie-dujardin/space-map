import {
	AddEquation,
	type Color,
	CustomBlending,
	DataTexture,
	FloatType,
	GLSL3,
	HalfFloatType,
	LinearFilter,
	Matrix3,
	Matrix4,
	type Mesh,
	type MeshStandardMaterial,
	NearestFilter,
	NoBlending,
	OneFactor,
	OneMinusSrcAlphaFactor,
	OrthographicCamera,
	type PerspectiveCamera,
	Quaternion,
	RedFormat,
	Scene,
	ShaderMaterial,
	type Texture,
	type TextureDataType,
	UnsignedByteType,
	Vector2,
	Vector3,
	Vector4,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { kmToScene } from '#lib/math/units.ts';
import { glslVec3 } from '#lib/scene/dust/glsl.ts';
import { EXPOSURE_UNIFORMS } from '#lib/scene/exposure/uniforms.ts';
import { passJitter } from '#lib/scene/dust/star-dust.ts';
import { BLUE_NOISE_SIZE, blueNoise } from '#lib/scene/glow/blue-noise.ts';
import { subTexel } from '#lib/scene/glow/march.ts';
import {
	eyeToLogDepthGlsl,
	isReversedDepth,
	logDepthToEyeGlsl
} from '#lib/scene/setup/depth-mode.ts';
import { chainShaderHook, setDefine } from '#lib/scene/shaders/program-cache-key.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { effectiveRadiusKm } from '#lib/types/objects.ts';
import { ECLIPSE_FACTOR_GLSL, getEclipseSceneUniforms } from './eclipse-shadow';
import { NOISE_VALUE_GLSL, SCORE_SIZE, makeCloudNoise, type CloudNoise } from './cloud-noise';
import { CloudHistory, cloudTarget, type CloudView } from './cloud-history';
import { TENT_GLSL } from './cloud-tent';
import { FULLSCREEN_VERTEX, fullscreen } from './fullscreen';
import { CLOUD_LIGHT_GLSL, GROUND_ALBEDO, MIN_SUN, MIN_VIEW } from './cloud-light';
import {
	NIGHT_LIGHT_GLSL,
	NIGHT_LIGHT_UNIFORMS,
	TERMINATOR_HIGH,
	nightLightMap
} from './night-lights';
import { MAX_SHINERS } from './planetshine';
import type { CloudNode } from './clouds';
import {
	CLOUD_SHAPE_GLSL,
	CROSS_FADE_GLSL,
	SLAB_SPAN_GLSL,
	SHADOW_WARP_GLSL,
	SHAPE_CONSTANTS,
	SLAB_TOP_KM,
	STREAK_GLSL,
	WEATHER_KM,
	VOLUME_FROM_PX,
	depthLift,
	glslFloat,
	horizonReliefPx,
	STEP_LIMIT,
	marchReach,
	volumeShare,
	weatherHalfAngle
} from './cloud-volume-shape';
import { CloudWeather, type WeatherGround, cloudTopKm } from './cloud-weather';
import { CLOUD_TIER_GLSL } from './cloud-stack';
import { cloudTierGrey } from './cloud-tiles';
import {
	SUN_TINT_GLSL,
	type SunTransmittanceUniforms,
	sunTransmittanceUniforms
} from './sun-transmittance';

/**
 * Volumetric clouds over the body under the camera. A march through the slab
 * of the cloud layer draws into a target at a part of the screen's
 * resolution.
 *
 * - Density: the opacity of the weather map (`cloud-weather.ts`) over the
 *   column there, shaped by a profile by type. Inside a texel it breaks into
 *   elements and gaps of the same mean, placed by octaves of tiling noise
 *   (`cloud-noise.ts`) and eroded at their rims by a finer noise. Each
 *   octave fades in with the pixel's width and the distance (`DETAIL`), the
 *   same from any side. The noise is read at
 *   the column's place on the datum, so a column keeps its mean opacity. See
 *   `cloud-volume-shape.ts`.
 * - Steps: even from outside the slab. From inside it, short at the camera,
 *   and they grow with the distance (`marchStep`).
 * - Model: where the bundle has the weather model's picture of the snapshot,
 *   its base and ceiling make the column, a gap between its layers stays
 *   clear, its convective share makes towers, and its wind draws the streaks
 *   of thin high cloud. Without it the column is guessed from the top, and
 *   the streaks run east.
 * - Light: the optical depth to the Sun over a few steps, each through the
 *   column of its own place, so a tall cloud shades a low one. The sources
 *   (`cloud-light.ts`) are in the units of the scene's lights, so a thick
 *   layer is as bright as the flat shell's. The Sun's light is that of the
 *   scene through the air (`sun-transmittance.ts`), cut by eclipses and by
 *   the body's own shadow. The sky lights the tops, and the ground the bases.
 *   The map's brightness scales it, as it scales the flat shell.
 * - Frame: the body's own, in km, where its ellipsoid is a sphere of the
 *   equatorial radius. The camera is its origin's offset, found in float64.
 * - Far and near: from far a cloud's height is under a pixel, and the flat
 *   shell is the layer. Over a band of altitude (`volumeShare`) the shell
 *   reads the target and draws the cross-fade of both. Past the band a
 *   composite draws the target alone, after the shell and before the air.
 * - Order: the composite tests the clouds' depth, so terrain in front hides
 *   them. From high up it tests at the slab's top, which coarse terrain does not
 *   reach (`depthLift`). It writes no depth: as with the flat shell, transparents drawn later
 *   show through. The air past that depth counts by what the clouds let through.
 *   Inside the air's shell the march stops at the depth of the terrain and the
 *   models. A ray that is clear up to there goes on, through a model and past a
 *   ridge at its texel: the composite's taps would else spread the hole over the
 *   cloud beside it. Not on into the ground, where columns hold cloud too.
 * - Passes: one a frame, each with another jitter and place in the texel,
 *   blends into the average of the last ones (`cloud-history.ts`). At rest the
 *   march stops once the average has settled.
 *
 * One body at a time: the nearest that has a weather layer of its own.
 */

/** What a level of the option affords: the target's divisor of the screen, and
 *  how many times finer it grows from altitude (`marchReach`); the steps of a
 *  ray from outside the slab (`STEP_LIMIT` times as many at most from inside)
 *  and of each ray to the Sun, the weather map's edge, the width of the weather
 *  model's fields, passes at rest, whose jitters repeat in motion. */
export interface CloudVolumePlan {
	divisor: number;
	reach: number;
	steps: number;
	lightSteps: number;
	weather: number;
	model: number;
	passes: number;
}

/** The first step of a ray to the Sun, and the growth of each next one. The
 *  last steps cross the slab under a Sun a few degrees high, where a tall
 *  cloud's shadow is over 100 km long. */
const LIGHT_FIRST_KM = 0.3;
const LIGHT_GROWTH = 3;
/** Footprint of a ray to the Sun's later steps, over their length: the second
 *  still finds the gaps between elements, so their sides are lit and shaded. */
const LIGHT_FOOT = 0.5;
/** Tiles of the cover field's octaves, and of the detail's that erode the rims,
 *  coarse to fine: the sizes of Earth's cloud elements. The coarsest is two
 *  tiles of no common period, and each octave is turned off the others' axes,
 *  so that no repeat shows over a wide view. */
const COVER_TILES_KM = [24, 37.3, 6.7, 1.83];
const DETAIL_TILES_KM = [3, 0.8];
/** The data's part in the cover field: its opacity over the mean of the texels
 *  `DATA_AROUND` times wider, over `DATA_SPREAD`, weighs `DATA_WEIGHT` against
 *  the noise's normal score. */
const DATA_AROUND = 8;
const DATA_SPREAD = 0.12;
const DATA_WEIGHT = 1;
/** How much sooner, in footprint, the relief's octaves come in than the cover's, in the view. */
const RELIEF_EARLY = 3;
/** Offset of the upper layer's field from the lower's: their elements fall
 *  independently, so the two let through what the column does. */
const UPPER_SHIFT_KM = [13.7, 26.3, 4.9];
/** Wind speeds (m/s) over which thin high cloud takes the wind's streaks, and
 *  over which the streets of convective cloud form, and their most share. */
const WISP_WIND_MS = [2, 8];
const STREET_WIND_MS = [10, 20];
const STREET_SHARE = 0.4;
/** Heights (km) between which the wind goes from the model's 700 hPa to its 300 hPa. */
const WIND_LEVELS_KM = [3, 9];
/** Width (km) of the ground whose night lights light a cloud's base. */
const NIGHT_SPREAD_KM = 8;
/** Distances from a camera inside a cloud over which the cloud fades in, so
 *  that from inside a cloud the view reaches past it. */
const NEAR_KM = [1, 8];
/** Extinction (per km) at the camera at which that fade is whole: it comes in
 *  with the cloud itself, so nothing pops as the camera enters a column. */
const NEAR_FULL = 1;
/** Footprint (km) at which the camera reads its own cloud. */
const NEAR_FOOT_KM = 0.1;
/** Width that a sample stands for, over its distance, and its largest (km). Of the
 *  distance alone: a share of the step's run would redraw a cloud as the camera
 *  tilts. The jitter and the passes cover the rest of the step. */
const DETAIL = 0.02;
const DETAIL_MAX_KM = 0.3;
/** Share of a nearby body's light (the Moon's) that a cloud sends back. The
 *  flat shell takes none, so a low share keeps the two close where they blend. */
const SHINE_GAIN = 0.1;
/** Height whose noon column splits a cloud's light between the Sun and the sky (`skyLightSplit`). */
const TINT_ALTITUDE_KM = 3;
/** Change of the Sun's sine along a ray, times the airmass, after which the
 *  march takes the air's light again; and the sine below which the airmass stops growing. */
const TINT_STEP = [0.03, 0.03];
/** Airmasses over which the march grades the air's light with height; the
 *  height (km) between the two at which it takes it, and the change of height
 *  after which it takes it again. */
const TINT_GRADE = [2, 4];
const TINT_SPAN_KM = 2;
/** Passes that the average holds: more is smoother, but blurs more in motion and
 *  keeps more of it once the camera rests. */
const AVERAGE_PASSES = 8;
/** Light that a ray keeps up to the terrain or a model for the way there to be clear. */
const CLEAR = 0.998;
/** Share of a march texel that the camera moves, or the view and the Sun turn,
 *  before the average needs to settle again. */
const POSE_MOVE = 0.5;
const POSE_TURN = 0.1;
/** Relative change of the light after which the average settles again. */
const POSE_LIGHT = 0.01;
/** The shadow map's edge over the weather map's, and its warp (`shadowWarp`). */
const SHADOW_SHARE = 2;
const SHADOW_WARP = 0.05;
/** Cells of a ray to the Sun, from the ground to the slab's top:
 *  `SHADOW_CELL_KM` of run over the ground, or longer so that `SHADOW_STEPS`
 *  reach the top. Each is cut to the layers of the column under its middle, and
 *  integrates the element it finds over its height there, so a layer thinner
 *  than a cell still casts and the shadow follows its height smoothly. */
const SHADOW_STEPS = 24;
const SHADOW_CELL_KM = 0.5;
/** Run over the ground of a ray to the Sun per element or gap it crosses,
 *  where the elements do not resolve: it matches the resolved shadow's mean
 *  under broken cloud with the Sun 15° high. */
const SHADOW_ELEMENT_KM = 6;
/** Turn of the Sun (radians) that needs a new shadow. */
const SHADOW_TURN = 0.002;

/** Slots of no shiner, for a body without planetshine. */
const EMPTY_SHINE = {
	dir: Array.from({ length: MAX_SHINERS }, () => new Vector4()),
	light: Array.from({ length: MAX_SHINERS }, () => new Vector3())
};

/** What the march and the shadow share: the uniforms, the weather and the optics of the cloud. */
function opticsFragment(plan: CloudVolumePlan): string {
	return /* glsl */ `
precision highp sampler3D;
#include <common>
#define STEPS ${plan.steps}
#define LIGHT_STEPS ${plan.lightSteps}
#define SHADOW_STEPS ${SHADOW_STEPS}

${CLOUD_SHAPE_GLSL}
${STREAK_GLSL}
${SLAB_SPAN_GLSL}
${CLOUD_LIGHT_GLSL}
uniform vec3 uSunDir;
uniform vec3 uEclipseSelfPos;
${ECLIPSE_FACTOR_GLSL}
${SUN_TINT_GLSL}

uniform sampler2D uWeather;
uniform mat3 uWeatherAxes;
uniform float uWeatherTan;
uniform float uWeatherTexelKm;
uniform sampler2D uTier;
uniform sampler2D uTierTop;
uniform float uTopKm;
${CLOUD_TIER_GLSL}
uniform sampler3D uBase;
uniform sampler3D uDetail;
uniform sampler2D uScores;
uniform vec2 uScoreRange;
uniform float uDetailMean;
${NOISE_VALUE_GLSL}
uniform highp sampler2D uNoise;
uniform float uJitter;
uniform vec2 uSubTexel;
uniform vec2 uTexel;
uniform mat3 uRayAxes;
uniform vec4 uLens;
uniform mat3 uToBody;
uniform vec3 uCamQ;
uniform float uCamAlt;
uniform float uRadius;
uniform vec3 uSunQ;
uniform vec3 uCamWorld;
uniform float uScenePerKm;
uniform float uTexelAngle;
uniform vec3 uSunLight;
uniform vec3 uAmbient;
uniform sampler2D uSceneDepth;
uniform sampler2D uGroundDepth;
uniform float uUseDepth;
uniform float uReversedDepth;
uniform float uCameraNear;
uniform float uCameraFar;
uniform vec3 uCamForward;
uniform bool uPhysical;
#ifdef CLOUD_MODEL
uniform sampler2D uLayers;
uniform sampler2D uWinds;
uniform float uWindMs;
#endif
#ifdef CLOUD_NIGHT
uniform sampler2D uNightMap;
uniform float uNightLod;
${NIGHT_LIGHT_GLSL}
#endif
uniform vec4 uShineDir[ ${MAX_SHINERS} ];
uniform vec3 uShineLight[ ${MAX_SHINERS} ];

// (opacity, top km, base km, brightness) at the unit direction dir of the
// body's frame, over a footprint footKm wide.
vec4 weather( vec3 dir, float footKm ) {
	vec3 m = dir * uWeatherAxes;
	if ( m.z > 0.0 ) {
		vec2 g = m.xy / ( m.z * uWeatherTan );
		if ( abs( g.x ) < 1.0 && abs( g.y ) < 1.0 ) {
			vec4 t = textureLod( uWeather, g * 0.5 + 0.5, log2( max( footKm / uWeatherTexelKm, 1.0 ) ) );
			return vec4( t.r, t.gb * ${glslFloat(WEATHER_KM)}, t.a );
		}
	}
	vec2 uv = vec2( fract( atan( dir.z, - dir.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( dir.y, - 1.0, 1.0 ) ) / PI );
	vec4 tier = cloudTier( textureLod( uTier, uv, 0.0 ) );
	vec2 column = uTopKm > 0.0 ? cloudColumnAt( tier.a, textureLod( uTierTop, uv, 0.0 ).g * uTopKm ) : cloudColumn( tier.a );
	return vec4( tier.a, column.yx, luminance( tier.rgb ) );
}

// The model's (lower top km, upper base km, lower share, convective share)
// at the unit direction dir, over a footprint footKm wide. One layer of deck
// outside the map, and without the model.
vec4 layersAt( vec3 dir, float footKm ) {
#ifdef CLOUD_MODEL
	vec3 m = dir * uWeatherAxes;
	vec2 g = m.xy / ( m.z * uWeatherTan );
	if ( m.z > 0.0 && abs( g.x ) < 1.0 && abs( g.y ) < 1.0 ) {
		vec4 t = textureLod( uLayers, g * 0.5 + 0.5, log2( max( footKm / ( 4.0 * uWeatherTexelKm ), 1.0 ) ) );
		return vec4( t.xy * ${glslFloat(WEATHER_KM)}, t.zw );
	}
#endif
	return vec4( 0.0, 0.0, 1.0, 0.0 );
}

// The model's winds (m/s; east and north at 700 hPa, then at 300 hPa) at the
// unit direction dir. A ray reads them once: they change over the model's
// grid, far more slowly than the cloud. None without the model.
vec4 windsAt( vec3 dir, float footKm ) {
#ifdef CLOUD_MODEL
	vec3 m = dir * uWeatherAxes;
	vec2 g = clamp( m.xy / ( m.z * uWeatherTan ), - 1.0, 1.0 );
	vec4 t = textureLod( uWinds, g * 0.5 + 0.5, log2( max( footKm / ( 4.0 * uWeatherTexelKm ), 1.0 ) ) );
	return uWindMs * ( t * 255.0 - 127.0 ) / 127.0;
#else
	return vec4( 0.0 );
#endif
}

// The satellite's own pattern at the unit direction dir, where the column's
// opacity is c: where it is over that of the texels around, the elements gather.
float dataAnomaly( vec3 dir, float c, float footKm ) {
	return clamp( ( c - weather( dir, ${glslFloat(DATA_AROUND)} * max( footKm, uWeatherTexelKm ) ).x ) / ${glslFloat(DATA_SPREAD)}, - 3.0, 3.0 );
}

// A normal score of the noise and of the data together.
float dataScore( float noise, float data ) {
	return ( noise + ${glslFloat(DATA_WEIGHT)} * data ) / sqrt( 1.0 + ${glslFloat(DATA_WEIGHT * DATA_WEIGHT)} );
}

// Turns of the octaves off each other's axes.
const mat3 COVER_TURN_A = mat3( 0.8, 0.36, - 0.48, - 0.6, 0.48, - 0.64, 0.0, 0.8, 0.6 );
const mat3 COVER_TURN_B = mat3( 0.6, 0.0, 0.8, 0.64, 0.6, - 0.48, - 0.48, 0.8, 0.36 );

// Normal score of the cover noise at uvw.
float coverScore( vec3 uvw ) {
	float v = clamp( ( cloudValue( texture( uBase, fract( uvw ) ) ) - uScoreRange.x ) / uScoreRange.y, 0.0, 1.0 );
	return textureLod( uScores, vec2( ( v * ${glslFloat(SCORE_SIZE - 1)} + 0.5 ) / ${glslFloat(SCORE_SIZE)}, 0.5 ), 0.0 ).r;
}

// Normal scores of the cover noise's octaves at q: the two coarse tiles, then
// the middle and the fine one where their weights are not 0. The last two at
// q + rise, in 3D: drawn straight down, an element's rim would stand as streaks.
vec4 octavesAt( vec3 q, vec3 weights, vec3 rise ) {
	vec4 scores = vec4(
		coverScore( q / ${glslFloat(COVER_TILES_KM[0])} ),
		coverScore( COVER_TURN_A * q / ${glslFloat(COVER_TILES_KM[1])} + vec3( 0.53, 0.29, 0.83 ) ),
		0.0,
		0.0
	);
	q += rise;
	if ( weights.y > 0.0 ) scores.z = coverScore( COVER_TURN_B * q / ${glslFloat(COVER_TILES_KM[2])} + vec3( 0.31, 0.57, 0.19 ) );
	if ( weights.z > 0.0 ) scores.w = coverScore( COVER_TURN_A * COVER_TURN_B * q / ${glslFloat(COVER_TILES_KM[3])} + vec3( 0.71, 0.13, 0.43 ) );
	return scores;
}

// columnOptics at h of the element that opticsAt found: form (opacity of the
// column, then the form's opacity, edge and flat top), field (cover field,
// relief field, resolve) and slab. A cover field under 0 is the mass under a
// dense cover's elements, its extinction in the relief's place. 0 off the slab.
// Plain vectors: a weak GPU keeps a struct at half precision.
vec3 elementAt( vec4 form, vec3 field, vec2 slab, float h ) {
	if ( h <= slab.x || h >= slab.y ) return vec3( 0.0 );
	if ( field.x < 0.0 ) return vec3( field.y, 0.0, 0.0 );
	return columnOptics( form.x, vec4( form.yzw, 0.0 ), field.x, field.y, field.z, h, slab );
}

// How far the elements of the column w show (elementResolve), where the view's
// pixel spans pixelKm and a sample footKm. The light in a column takes that column's
// share, or one still drawn whole would be lit and seen at a slant as elements.
float columnResolve( float pixelKm, float footKm, vec4 w ) {
	return min( elementResolve( pixelKm, w.x, w.y - w.z ), octaveWeight( footKm, ${glslFloat(COVER_TILES_KM[0])} ) );
}

// (extinction per km, vertical optical depth of the column through the
// element, share of it above h) at p, h over the datum, in the column w with the model's layers
// lw and winds winds, where a sample of the march spans footKm. view is what
// the view's sample sets, which its light steps share:
// - x: the pixel's width, to which the elements resolve (footKm blurs the
//   octaves, not the elements' shapes);
// - y: the footprint of the tops' relief, finer than footKm in the view only,
//   where it shades (in the light steps it would cost a third of the march);
// - z: dataAnomaly's, which changes over several texels.
// form, field, slab: the element it found (see elementAt), where the result is
// not 0; else 0, so that no reader takes an unset value for a layer.
vec3 opticsAt( vec3 p, float h, vec4 w, vec4 lw, vec4 winds, float footKm, vec3 view, out vec4 form, out vec3 field, out vec2 slab ) {
	form = vec4( 0.0 );
	field = vec3( 0.0 );
	slab = vec2( 0.0 );
	if ( w.x <= 0.004 || h <= w.z || h >= w.y ) return vec3( 0.0 );
	float c = w.x;
	// The column's place on the datum: the field is the same all up a column.
	vec3 q = p * ( uRadius / ( uRadius + h ) );
	vec3 east = localEast( p );
	vec3 along = east;
#ifdef CLOUD_MODEL
	vec4 layer = cloudLayer( h, w.zy, lw.x, lw.y, lw.z );
	if ( layer.z <= 0.0 ) return vec3( 0.0 );
	c = layerOpacity( c, layer.z );
	slab = layer.xy;
	vec3 kinds = modelKinds( c, slab.y, slab.x, lw.w * ( 1.0 - layer.w ) );
	if ( layer.w > 0.0 ) q += ${glslVec3(UPPER_SHIFT_KM)};
	vec3 up = p / ( uRadius + h );
	vec2 wind = mix( winds.xy, winds.zw, smoothstep( ${glslFloat(WIND_LEVELS_KM[0])}, ${glslFloat(WIND_LEVELS_KM[1])}, 0.5 * ( slab.x + slab.y ) ) );
	float speed = length( wind );
	if ( speed > 0.1 ) along = ( wind.x * east + wind.y * cross( up, east ) ) / speed;
	float streaks = min( kinds.z * smoothstep( ${glslFloat(WISP_WIND_MS[0])}, ${glslFloat(WISP_WIND_MS[1])}, speed )
		+ kinds.y * ${glslFloat(STREET_SHARE)} * smoothstep( ${glslFloat(STREET_WIND_MS[0])}, ${glslFloat(STREET_WIND_MS[1])}, speed ), 1.0 );
#else
	vec3 kinds = formKinds( c, w.y, w.z );
	vec2 found = formSlab( c, w.zy, kinds );
	if ( h <= found.x ) return vec3( 0.0 );
	slab = found;
	float streaks = kinds.z;
#endif
	vec4 look = formLook( kinds );
	// Under a dense cover's elements, the rest of the column as a plain mass, which
	// shows in the gaps between them.
	vec3 split = denseSplit( c, look.x, slab );
	if ( h <= split.x ) {
		vec3 mass = massOptics( c, slab, split.x, h );
		form = vec4( c, look.xyz );
		field = vec3( - 1.0, mass.x, 0.0 );
		slab.y = split.x;
		return mass;
	}
	// A column through an element is the element over the mass.
	float massTau = - log( 1.0 - 0.97 * clamp( c, 0.0, 1.0 ) ) * ( split.x - slab.x ) / ( slab.y - slab.x );
	slab.x = split.x;
	c = split.y;
	look.x = split.z;
	float coarse = octaveWeight( footKm, ${glslFloat(COVER_TILES_KM[0])} );
	float resolve = columnResolve( view.x, footKm, w );
	float cover = 0.5;
	float relief = 0.5;
	if ( resolve > 0.0 ) {
		vec3 octaves = formOctaves( kinds );
		vec3 weights = octaves * vec3(
			coarse,
			octaveWeight( footKm, ${glslFloat(COVER_TILES_KM[2])} ),
			octaveWeight( footKm, ${glslFloat(COVER_TILES_KM[3])} )
		);
		float reliefFoot = mix( footKm, view.y, denseShare( elementCover( c, look.x ) ) );
		vec3 reliefWeights = octaves * RELIEF_OCTAVES * vec3(
			coarse,
			octaveWeight( reliefFoot, ${glslFloat(COVER_TILES_KM[2])} ),
			octaveWeight( reliefFoot, ${glslFloat(COVER_TILES_KM[3])} )
		);
		vec3 reads = max( weights, reliefWeights );
		vec4 plain = vec4( 0.0 );
		vec4 streak = vec4( 0.0 );
		vec3 rise = p * ( h / ( uRadius + h ) );
		if ( streaks < 1.0 ) plain = octavesAt( q, reads, rise );
		if ( streaks > 0.0 ) {
			vec4 pair = streakPair( along );
			streak = pair.z * octavesAt( streakPlace( q, STREAK_AXES[ int( pair.x ) ] ), reads, rise );
			if ( pair.w > 0.0 ) streak += pair.w * octavesAt( streakPlace( q, STREAK_AXES[ int( pair.y ) ] ), reads, rise );
			streak /= max( length( pair.zw ), 1e-6 );
		}
		vec3 coverWeights = weights * vec3( 1.0, vec2( denseOctaves( elementCover( c, look.x ) ) ) );
		cover = coverField( dataScore( octaveScore( plain, coverWeights ), view.z ), dataScore( octaveScore( streak, coverWeights ), view.z ), streaks );
		relief = coverField( octaveScore( plain, reliefWeights ), octaveScore( streak, reliefWeights ), streaks );
		vec2 erode = vec2(
			octaveWeight( footKm, ${glslFloat(DETAIL_TILES_KM[0])} ),
			octaveWeight( footKm, ${glslFloat(DETAIL_TILES_KM[1])} )
		);
		vec2 lumps = vec2(
			octaveWeight( reliefFoot, ${glslFloat(DETAIL_TILES_KM[0])} ),
			octaveWeight( reliefFoot, ${glslFloat(DETAIL_TILES_KM[1])} )
		);
		if ( lumps.x > 0.0 ) {
			// In 3D, so that the sides of an element break up as its top does.
			vec3 e = q + rise;
			vec2 d = vec2( detailValue( texture( uDetail, fract( e / ${glslFloat(DETAIL_TILES_KM[0])} ) ) ) - uDetailMean, 0.0 );
			if ( lumps.y > 0.0 ) d.y = 0.5 * ( detailValue( texture( uDetail, fract( e / ${glslFloat(DETAIL_TILES_KM[1])} + 0.37 ) ) ) - uDetailMean );
			cover = erodedField( cover, elementCover( c, look.x ), look.w * dot( erode, d ) );
			relief = clamp( relief + dot( lumps, d ), 0.0, 1.0 );
		}
	}
	look.y = footEdge( look.y, view.x );
	form = vec4( c, look.xyz );
	field = vec3( cover, relief, resolve );
	vec3 optics = columnOptics( c, look, cover, relief, resolve, h, slab );
	float tau = optics.y + massTau;
	return vec3( optics.x, tau, optics.y * optics.z / max( tau, 1e-6 ) );
}

// Whether the body hides the Sun from p.
bool inShadow( vec3 p ) {
	float b = dot( p, uSunQ );
	return b < 0.0 && length( p - b * uSunQ ) < uRadius;
}

`;
}

function marchFragment(plan: CloudVolumePlan): string {
	return /* glsl */ `
${opticsFragment(plan)}
layout( location = 0 ) out highp vec4 outColor;
layout( location = 1 ) out highp vec4 outDepth;

// Per unit of sunlight, as the flat shell takes them, at the world position at
// from its own height: the direct light less the sky's part, and the sky's.
void airLight( vec3 at, out vec3 sun, out vec3 sky ) {
	vec3 air = atmoTSquash( ( at - uAtmoTCenter ) / uAtmoTRadiusScene );
	sun = ( uAtmoTEnable < 0.5 ? vec3( 1.0 ) : atmoTSunlight( air, uSunDir ) ) * atmoSkyDirect();
	sky = atmoSkyLight( at, normalize( at - uAtmoTCenter ), uSunDir, max( length( air ) - 1.0, 0.0 ) );
}

// How far the camera is inside a cloud, from 0 to 1.
float cloudAtCamera() {
	if ( uCamAlt >= CLOUD_SLAB_TOP_KM ) return 0.0;
	vec3 n = uCamQ / ( uRadius + uCamAlt );
	vec4 w = weather( n, ${glslFloat(NEAR_FOOT_KM)} );
	if ( w.x <= 0.004 || uCamAlt <= w.z || uCamAlt >= w.y ) return 0.0;
	vec3 view = vec3( ${glslFloat(NEAR_FOOT_KM)}, ${glslFloat(NEAR_FOOT_KM)}, dataAnomaly( n, w.x, ${glslFloat(NEAR_FOOT_KM)} ) );
	vec4 form;
	vec3 field;
	vec2 slab;
	float sigma = opticsAt( uCamQ, uCamAlt, w, layersAt( n, ${glslFloat(NEAR_FOOT_KM)} ), windsAt( n, ${glslFloat(NEAR_FOOT_KM)} ), ${glslFloat(NEAR_FOOT_KM)}, view, form, field, slab ).x;
	return smoothstep( 0.0, ${glslFloat(NEAR_FULL)}, sigma );
}

// Distance (km) of the scene's depth z on a ray at cosine fwd to the view; far where nothing is.
float solidAt( float z, float fwd ) {
	bool hit = uReversedDepth > 0.5 ? z > 0.0 : z < 1.0;
	if ( ! hit || fwd <= 1e-4 ) return 1e9;
	float w = uReversedDepth > 0.5
		? uCameraNear * uCameraFar / ( z * ( uCameraFar - uCameraNear ) + uCameraNear )
		: ${logDepthToEyeGlsl('z', 'uCameraFar')};
	return w / fwd / uScenePerKm;
}

void main() {
	outColor = vec4( 0.0 );
	outDepth = vec4( 0.0 );
	vec2 ndc = ( gl_FragCoord.xy + uSubTexel ) * uTexel * 2.0 - 1.0;
	vec3 rdWorld = normalize( uRayAxes * vec3( ( ndc + uLens.zw ) * uLens.xy, - 1.0 ) );
	vec3 dq = uToBody * rdWorld;
	float dqLen = length( dq );
	vec3 d = dq / dqLen;
	vec2 span = slabSpan( uCamQ, d, uCamAlt, uRadius, CLOUD_SLAB_BASE_KM, CLOUD_SLAB_TOP_KM );
	if ( span.x >= span.y ) return;
	float evenKm = ( span.y - span.x ) / dqLen / float( STEPS );

	float nextKm = span.x / dqLen;
	float endKm = span.y / dqLen;
	float solidKm = 1e9;
	float farKm = 1e9;
	if ( uUseDepth > 0.5 ) {
		float fwd = dot( rdWorld, uCamForward );
		vec2 at = gl_FragCoord.xy * uTexel;
		solidKm = solidAt( texture( uSceneDepth, at ).x, fwd );
		// The farthest ground that the composite's taps can take this texel for.
		float z = texture( uGroundDepth, at ).x;
		for ( int y = - 1; y <= 1; y ++ ) {
			for ( int x = - 1; x <= 1; x ++ ) {
				float zBy = texture( uGroundDepth, at + 1.5 * vec2( x, y ) * uTexel ).x;
				z = uReversedDepth > 0.5 ? min( z, zBy ) : max( z, zBy );
			}
		}
		farKm = solidAt( z, fwd );
		if ( solidKm <= nextKm ) {
			solidKm = 1e9;
			endKm = min( endKm, farKm );
		}
	}
	if ( nextKm >= endKm ) return;

	ivec2 cell = ivec2( gl_FragCoord.xy ) & ${BLUE_NOISE_SIZE - 1};
	float jitter = fract( texelFetch( uNoise, cell, 0 ).r + uJitter );
	float inside = cloudAtCamera();
	float phase = cloudPhase( dot( d, uSunQ ) );

	float transmit = 1.0;
	float depthSum = 0.0;
	vec3 light = vec3( 0.0 );
	// (height km, Sun's sine) where the air's light was taken.
	vec2 litAt = vec2( - 1e6 );
	float eclipse = 1.0;
	vec3 sun0 = vec3( 0.0 );
	vec3 sky0 = vec3( 0.0 );
	bool graded = false;
	vec3 sunSlope = vec3( 0.0 );
	vec3 skySlope = vec3( 0.0 );
	vec4 winds = vec4( 0.0 );
	bool windy = false;
	bool cut = false;
	float cutKm = 0.0;
	for ( int i = 0; i < ${STEP_LIMIT} * STEPS && nextKm < endKm; i ++ ) {
		if ( cut ) {
			if ( transmit < ${glslFloat(CLEAR)} ) break;
			// The whole step again, so the steps are those of the texels beside the silhouette.
			cut = false;
			solidKm = 1e9;
			endKm = min( endKm, farKm );
			nextKm = cutKm;
		}
		float dtKm = min( marchStep( nextKm, evenKm, float( STEPS ) ), endKm - nextKm );
		if ( nextKm + dtKm > solidKm ) {
			cut = true;
			cutKm = nextKm;
			dtKm = solidKm - nextKm;
		}
		float s = ( nextKm + jitter * dtKm ) * dqLen;
		nextKm += dtKm;
		vec3 p = uCamQ + d * s;
		float r = length( p );
		float h = r - uRadius;
		float rise = dot( d, p ) / r;
		float pixelKm = s / dqLen * uTexelAngle;
		float footKm = max( pixelKm, min( ${glslFloat(DETAIL)} * s / dqLen, ${glslFloat(DETAIL_MAX_KM)} ) );
		vec4 w = weather( p / r, footKm );
		if ( w.x <= 0.004 || h <= w.z || h >= w.y ) continue;
		vec4 lw = layersAt( p / r, footKm );
		if ( ! windy ) {
			windy = true;
			winds = windsAt( p / r, footKm );
		}
		vec3 view = vec3( pixelKm, footKm / ${glslFloat(RELIEF_EARLY)}, 0.0 );
		float unresolved = 1.0 - columnResolve( pixelKm, footKm, w );
		// Not by this column's share: a light step can reach one that resolves sooner.
		if ( pixelKm < ${glslFloat(SHAPE_CONSTANTS.ELEMENT_BROKEN_FROM_KM)} ) view.z = dataAnomaly( p / r, w.x, footKm );
		vec4 form;
		vec3 field;
		vec2 slab;
		vec3 optics = opticsAt( p, h, w, lw, winds, footKm, view, form, field, slab );
		float sigma = optics.x;
		if ( sigma <= 0.0 ) continue;
		sigma *= mix( 1.0, smoothstep( ${glslFloat(NEAR_KM[0])}, ${glslFloat(NEAR_KM[1])}, s / dqLen ), inside );
		// Where the elements do not resolve, a column is drawn as the flat shell draws it:
		// as opaque from any height, and without the ground's light on its base.
		float muView = max( abs( rise ), ${glslFloat(MIN_VIEW)} );
		float slant = mix( 1.0, muView, unresolved );
		sigma *= slant;
		muView /= slant;

		// The air's light, from the sample's own height. Under a low Sun it changes
		// with height fast: taken at a second height there and log-linear between.
		// Taken again where the Sun's sine has moved by a share of the airmass, or
		// the height by the span: light taken in the Earth's shadow is 0, and no
		// slope from there lights the cloud above it.
		float sunHeight = dot( p, uSunQ ) / r;
		float moved = sunHeight - litAt.y;
		if ( moved * moved > ${glslFloat(TINT_STEP[0] ** 2)} * ( sunHeight * sunHeight + ${glslFloat(TINT_STEP[1] ** 2)} )
			|| abs( h - litAt.x ) > ${glslFloat(TINT_SPAN_KM)} ) {
			vec3 at = uCamWorld + rdWorld * ( s / dqLen * uScenePerKm );
			if ( litAt.y < - 1e5 ) eclipse = eclipseFactorAt( at, uEclipseSelfPos, uSunDir );
			litAt = vec2( h, sunHeight );
			airLight( at, sun0, sky0 );
			float airmass = inversesqrt( sunHeight * sunHeight + ${glslFloat(TINT_STEP[1] ** 2)} );
			float grade = smoothstep( ${glslFloat(TINT_GRADE[0])}, ${glslFloat(TINT_GRADE[1])}, airmass );
			float lift = max( h + ( rise < 0.0 ? - ${glslFloat(TINT_SPAN_KM)} : ${glslFloat(TINT_SPAN_KM)} ), 0.0 ) - h;
			graded = grade > 0.0 && abs( lift ) > 1e-3;
			if ( graded ) {
				vec3 sun2;
				vec3 sky2;
				airLight( at + normalize( at - uAtmoTCenter ) * ( lift * uScenePerKm ), sun2, sky2 );
				sunSlope = grade * log( max( sun2, 1e-12 ) / max( sun0, 1e-12 ) ) / lift;
				skySlope = grade * log( max( sky2, 1e-12 ) / max( sky0, 1e-12 ) ) / lift;
			}
			sun0 *= uSunLight * eclipse;
			sky0 *= uSunLight * eclipse;
		}
		vec3 sun = sun0;
		vec3 sky = sky0;
		if ( graded ) {
			float dh = clamp( h - litAt.x, - ${glslFloat(2 * TINT_SPAN_KM)}, ${glslFloat(2 * TINT_SPAN_KM)} );
			sun *= exp( sunSlope * dh );
			sky *= exp( skySlope * dh );
		}
		sky += uAmbient;
#ifdef CLOUD_NIGHT
		// The night lights under the sample, as a plane that lights its base: a
		// base h up sees the ground about 2h across, so the lights blur with
		// height. Four taps off the texel grid, so the map's texels do not show.
		vec3 n = p / r;
		vec3 city = vec3( 0.0 );
		float nightDot = dot( n, uSunQ );
		if ( nightDot < ${glslFloat(TERMINATOR_HIGH)} ) {
			vec2 nuv = vec2( fract( atan( n.z, - n.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( n.y, - 1.0, 1.0 ) ) / PI );
			float lod = uNightLod + log2( max( 2.0 * h / ${glslFloat(NIGHT_SPREAD_KM)}, 1.0 ) );
			vec2 tap = exp2( lod ) / vec2( textureSize( uNightMap, 0 ) );
			vec3 lights = textureLod( uNightMap, nuv + tap * vec2( 0.375, 0.125 ), lod ).rgb
				+ textureLod( uNightMap, nuv + tap * vec2( - 0.125, 0.375 ), lod ).rgb
				+ textureLod( uNightMap, nuv + tap * vec2( - 0.375, - 0.125 ), lod ).rgb
				+ textureLod( uNightMap, nuv + tap * vec2( 0.125, - 0.375 ), lod ).rgb;
			city = PI * nightRadiance( 0.25 * lights, nightDot );
		}
#else
		vec3 city = vec3( 0.0 );
#endif

		float above = optics.y * optics.z;
		// A column whose elements do not resolve is its texel's mean: a deck.
		float deck = max( denseShare( elementCover( form.x, form.y ) ), unresolved );
		// The sky on the top, and the ground under the column on the base.
		float column = - log( 1.0 - ${glslFloat(SHAPE_CONSTANTS.FULL_OPACITY)} * w.x );
		vec3 ground = ${glslFloat(GROUND_ALBEDO)} * ( sun * max( sunHeight, 0.0 ) * groundTransmit( exp( - column / max( sunHeight, ${glslFloat(MIN_SUN)} ) ), column ) + sky ) + city;
		ground *= groundThrough( optics.y, rise );
		vec3 source = sky * ambientSource( above, muView ) + ( 1.0 - unresolved ) * ground * ambientSource( optics.y - above, muView );
		if ( ! inShadow( p ) ) {
			float tauSun = 0.0;
			float reach = 0.0;
			for ( int j = 0; j < LIGHT_STEPS; j ++ ) {
				float len = ${glslFloat(LIGHT_FIRST_KM)} * pow( ${glslFloat(LIGHT_GROWTH)}, float( j ) );
				vec3 q = p + uSunQ * ( reach + 0.5 * len );
				reach += len;
				float rq = length( q );
				float hq = rq - uRadius;
				if ( hq >= CLOUD_SLAB_TOP_KM ) break;
				// The first step is in the element p is in, a fraction of its lumps away: its
				// field is p's. The model's layers change over its grid: p's stand for the whole ray.
				if ( j == 0 ) {
					tauSun += elementAt( form, field, slab, hq ).x * len;
					continue;
				}
				float foot = max( ${glslFloat(LIGHT_FOOT)} * len, footKm );
				vec4 unusedForm;
				vec3 unusedField;
				vec2 unusedSlab;
				tauSun += opticsAt( q, hq, weather( q / rq, foot ), lw, winds, foot, vec3( view.x, foot, view.z ), unusedForm, unusedField, unusedSlab ).x * len;
			}
			vec2 depths = sunDepths( tauSun, above, sunHeight, deck );
			source += sun * ( phase * exp( - depths.x ) + diffuseSource( depths.y, faceCosine( depths.y, above, sunHeight ), optics.y, muView, deck ) );
		}
		// The light of nearby bodies (the Moon's on the Earth), as from a flat layer: no march to them.
		for ( int k = 0; k < ${MAX_SHINERS}; k ++ ) {
			if ( uShineDir[ k ].w <= 0.0 ) break;
			vec3 toShiner = normalize( uToBody * uShineDir[ k ].xyz );
			float height = dot( p, toShiner ) / r;
			if ( height <= 0.0 ) continue;
			float tauShine = above / max( height, 0.05 );
			source += ${glslFloat(SHINE_GAIN)} * uShineLight[ k ] * ( cloudPhase( dot( d, toShiner ) ) * exp( - tauShine ) + diffuseSource( tauShine, faceCosine( tauShine, above, height ), optics.y, muView, deck ) );
		}
		source *= w.w;
		float stepT = exp( - sigma * dtKm );
		float taken = transmit * ( 1.0 - stepT );
		light += source * taken;
		depthSum += taken * s / dqLen;
		transmit *= stepT;
		if ( transmit < 0.01 ) break;
	}
	float alpha = 1.0 - transmit;
	if ( ! uPhysical && alpha > 0.0 ) {
		float luma = luminance( light ) / alpha;
		light *= heldLuma( luma ) / max( luma, 1e-6 );
	}
	outColor = vec4( light, alpha );
	outDepth = vec4( depthSum, 0.0, alpha, 0.0 );
}
`;
}

/**
 * The part of the sunlight that reaches the ground through the cloud (R), and
 * that of it still in the beam (B), on the weather map's plane warped by
 * `shadowWarp`: from the ground of the body's height map, whose height it
 * keeps (G), up to the Sun.
 */
function shadowFragment(plan: CloudVolumePlan): string {
	return /* glsl */ `
${opticsFragment(plan)}
${SHADOW_WARP_GLSL}
layout( location = 0 ) out highp vec4 outShadow;
uniform float uShadowWarp;
uniform float uShadowSize;
uniform sampler2D uGround;
uniform float uGroundScale;
uniform float uGroundBias;

// Distance along a ray from radius r0, rising at cosine mu, to the height h over the datum.
float reachTo( float r0, float mu, float h ) {
	float r = uRadius + h;
	return max( sqrt( max( r * r - r0 * r0 * ( 1.0 - mu * mu ), 0.0 ) ) - r0 * mu, 0.0 );
}

// (base, top) of the column's lower or only layer, then of its upper, as
// opticsAt fills them; top <= base where there is none.
vec4 castLayers( vec4 w, vec4 lw ) {
#ifdef CLOUD_MODEL
	vec4 lower = cloudLayer( w.z, w.zy, lw.x, lw.y, lw.z );
	vec4 upper = cloudLayer( w.y, w.zy, lw.x, lw.y, lw.z );
	return vec4( lower.xy, upper.w > 0.0 ? upper.xy : vec2( 0.0 ) );
#else
	return vec4( formSlab( w.x, w.zy, formKinds( w.x, w.y, w.z ) ), vec2( 0.0 ) );
#endif
}

// Share of the vertical optical depth of the element that opticsAt found above h.
float elementShare( vec4 form, vec3 field, vec2 slab, float h ) {
	if ( h <= slab.x ) return 1.0;
	if ( h >= slab.y ) return 0.0;
	return elementAt( form, field, slab, h ).z;
}

void main() {
	vec2 s = gl_FragCoord.xy / uShadowSize * 2.0 - 1.0;
	float sl = min( length( s ), 1.0 );
	float gl = shadowUnwarp( sl, uShadowWarp );
	vec2 g = s * ( gl / max( length( s ), 1e-9 ) );
	vec3 dir = normalize( uWeatherAxes * vec3( g * uWeatherTan, 1.0 ) );
	// A texel's width on the ground: the warp's, and the plane's, which is finer off its centre.
	float plane = gl * uWeatherTan;
	float texelKm = 2.0 * uWeatherTan * uRadius / uShadowSize * shadowTexelShare( sl, uShadowWarp ) / ( 1.0 + plane * plane );
	vec2 uv = vec2( fract( atan( dir.z, - dir.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( dir.y, - 1.0, 1.0 ) ) / PI );
	float start = clamp( uGroundBias + uGroundScale * textureLod( uGround, uv, 0.0 ).r, 0.0, ${glslFloat(WEATHER_KM)} );
	outShadow = vec4( 1.0, start / ${glslFloat(WEATHER_KM)}, 1.0, 1.0 );
	float mu = dot( dir, uSunQ );
	if ( mu <= 0.0 ) return;
	float across = sqrt( 1.0 - mu * mu );
	float r0 = uRadius + start;
	vec3 p0 = dir * r0;
	vec4 winds = windsAt( dir, texelKm );
	float far = reachTo( r0, mu, CLOUD_SLAB_TOP_KM );
	float cell = max( ${glslFloat(SHADOW_CELL_KM)} / max( across, 1e-3 ), far / float( SHADOW_STEPS ) );
	// The mass's optical depth along the ray; per layer, the elements', and their cover, opacity
	// and resolve summed over the run. They resolve to the texel, as the view's do to its pixel.
	float massTau = 0.0;
	vec2 tau = vec2( 0.0 );
	vec2 cover = vec2( 0.0 );
	vec2 opacity = vec2( 0.0 );
	vec2 resolve = vec2( 0.0 );
	vec2 runs = vec2( 0.0 );
	for ( int j = 0; j < SHADOW_STEPS; j ++ ) {
		vec2 run = vec2( float( j ), float( j + 1 ) ) * cell;
		if ( run.x >= far ) break;
		vec3 n = normalize( p0 + uSunQ * ( 0.5 * ( run.x + run.y ) ) );
		vec4 w = weather( n, texelKm );
		if ( w.x <= 0.004 ) continue;
		vec4 lw = layersAt( n, texelKm );
		vec4 layers = castLayers( w, lw );
		for ( int k = 0; k < 2; k ++ ) {
			vec2 span = k == 0 ? layers.xy : layers.zw;
			vec2 slot = k == 0 ? vec2( 1.0, 0.0 ) : vec2( 0.0, 1.0 );
			// The part of the cell in the layer of the column under it.
			float lo = max( run.x, reachTo( r0, mu, span.x ) );
			float hi = min( run.y, reachTo( r0, mu, span.y ) );
			if ( hi <= lo ) continue;
			// A part can straddle the top of a dense cover's mass, under its elements:
			// each side takes its own kind, the middle's first, so the shadow does not
			// step where that top crosses a part's middle.
			for ( int side = 0; side < 2; side ++ ) {
				vec3 q = p0 + uSunQ * ( 0.5 * ( lo + hi ) );
				float rq = length( q );
				vec3 view = vec3( texelKm, texelKm, 0.0 );
				if ( columnResolve( texelKm, texelKm, w ) > 0.0 ) view.z = dataAnomaly( q / rq, w.x, texelKm );
				vec4 form;
				vec3 field;
				vec2 slab;
				float sigma = opticsAt( q, rq - uRadius, w, lw, winds, texelKm, view, form, field, slab ).x;
				if ( slab.y <= slab.x ) break;
				bool mass = field.x < 0.0;
				float cut = clamp( reachTo( r0, mu, mass ? slab.y : slab.x ), lo, hi );
				if ( mass ) {
					massTau += sigma * ( cut - lo );
					lo = cut;
				} else {
					// The element's own profile over the part, not its value at one height:
					// its top has relief, and a sample above or below it would step.
					float len = hi - cut;
					float hlo = length( p0 + uSunQ * cut ) - uRadius;
					float hhi = length( p0 + uSunQ * hi ) - uRadius;
					vec3 at = elementAt( form, field, slab, clamp( 0.5 * ( hlo + hhi ), slab.x + 1e-4, slab.y - 1e-4 ) );
					float share = elementShare( form, field, slab, hlo ) - elementShare( form, field, slab, hhi );
					float f = elementCover( form.x, form.y );
					tau += slot * at.y * share * len / max( hhi - hlo, 1e-6 );
					cover += slot * f * len;
					opacity += slot * ${glslFloat(SHAPE_CONSTANTS.FULL_OPACITY)} * form.x / max( f, 1e-6 ) * len;
					resolve += slot * field.z * len;
					runs += slot * len;
					hi = cut;
				}
				if ( hi - lo < 1e-4 ) break;
			}
		}
	}
	// Where the elements do not resolve, the samples read the texel's mean. A
	// slant ray through broken cloud crosses elements and gaps, not the mean:
	// about one more of each per SHADOW_ELEMENT_KM of its run over the ground.
	float light = exp( - massTau );
	for ( int k = 0; k < 2; k ++ ) {
		vec2 slot = k == 0 ? vec2( 1.0, 0.0 ) : vec2( 0.0, 1.0 );
		float run = dot( runs, slot );
		if ( run <= 0.0 ) continue;
		float t = dot( tau, slot );
		float f = dot( cover, slot ) / run;
		float o = min( dot( opacity, slot ) / run, ${glslFloat(SHAPE_CONSTANTS.FULL_OPACITY)} );
		float inside = t * log( 1.0 - o ) / min( log( 1.0 - f * o ), - 1e-6 );
		float crossings = 1.0 + run * across / ${glslFloat(SHADOW_ELEMENT_KM)};
		light *= mix( pow( 1.0 - f + f * exp( - inside / crossings ), crossings ), exp( - t ), dot( resolve, slot ) / run );
	}
	outShadow.r = groundTransmit( light, - log( max( light, 1e-30 ) ) * mu );
	outShadow.b = light;
}
`;
}

function compositeFragment(): string {
	const reversed = isReversedDepth();
	return /* glsl */ `
uniform sampler2D uColor;
uniform sampler2D uDepth;
uniform vec2 uResolution;
uniform vec2 uMarchTexel;
uniform vec4 uLens;
uniform float uScenePerKm;
uniform float uCameraNear;
uniform float uCameraFar;
uniform mat3 uViewToBody;
uniform vec3 uCamQ;
uniform float uCamAlt;
uniform float uRadius;
uniform float uLift;
${TENT_GLSL}
${SLAB_SPAN_GLSL}

void main() {
	vec2 uv = gl_FragCoord.xy / uResolution;
	vec4 cloud = cloudTent( uColor, uv, uMarchTexel );
	if ( cloud.a < 0.002 ) discard;
	// The distance from the same taps as the colour, so a fringe has its cloud's depth.
	vec4 depth = cloudTent( uDepth, uv, uMarchTexel );
	float km = depth.r / max( depth.b, 1e-6 );
	vec2 ndc = uv * 2.0 - 1.0;
	vec3 view = vec3( ( ndc + uLens.zw ) * uLens.xy, - 1.0 );
	if ( uLift > 0.0 ) {
		vec3 dq = uViewToBody * normalize( view );
		float dqLen = length( dq );
		vec2 top = sphereHits( uCamQ, dq / dqLen, uCamAlt, uRadius, ${glslFloat(SLAB_TOP_KM)} );
		if ( top.x <= top.y ) km = mix( km, min( km, top.x / dqLen ), uLift );
	}
	float w = km * uScenePerKm / length( view );
	gl_FragDepth = ${
		reversed
			? 'clamp( ( uCameraNear * uCameraFar / w - uCameraNear ) / ( uCameraFar - uCameraNear ), 0.0, 1.0 )'
			: eyeToLogDepthGlsl('w', 'uCameraFar')
	};
	gl_FragColor = cloud;
}
`;
}

/** The flat shell's cross-fade to the target, on its own lit colour. */
const SHELL_MIX_PARS = /* glsl */ `
#ifdef CLOUD_VOLUME_MIX
uniform sampler2D uCloudVolumeColor;
uniform vec2 uCloudVolumeTexel;
uniform vec2 uCloudVolumeResolution;
uniform float uCloudVolumeShare;
${TENT_GLSL}
${CROSS_FADE_GLSL}
#endif
`;

const SHELL_MIX = /* glsl */ `
#ifdef CLOUD_VOLUME_MIX
{
	vec4 volume = cloudTent( uCloudVolumeColor, gl_FragCoord.xy / uCloudVolumeResolution, uCloudVolumeTexel );
	vec4 shell = vec4( gl_FragColor.rgb * gl_FragColor.a, gl_FragColor.a );
	vec4 mixed = crossFade( shell, volume, uCloudVolumeShare );
	gl_FragColor = vec4( mixed.rgb / max( mixed.a, 1e-4 ), mixed.a );
}
#endif
`;

interface ShellMix {
	uCloudVolumeColor: { value: Texture | null };
	uCloudVolumeTexel: { value: Vector2 };
	uCloudVolumeResolution: { value: Vector2 };
	uCloudVolumeShare: { value: number };
}

/** The shell's cross-fade uniforms. The hook is chained once per material and
 *  stays; `CLOUD_VOLUME_MIX` turns it on. */
function shellMix(material: MeshStandardMaterial): ShellMix {
	const data = material.userData as { cloudVolumeMix?: ShellMix };
	if (data.cloudVolumeMix) return data.cloudVolumeMix;
	const uniforms: ShellMix = {
		uCloudVolumeColor: { value: null },
		uCloudVolumeTexel: { value: new Vector2(1, 1) },
		uCloudVolumeResolution: { value: new Vector2(1, 1) },
		uCloudVolumeShare: { value: 0 }
	};
	data.cloudVolumeMix = uniforms;
	chainShaderHook(material, 'cloudVolumeMix', (shader) => {
		Object.assign(shader.uniforms, uniforms);
		shader.fragmentShader = shader.fragmentShader
			.replace('#include <common>', `#include <common>\n${SHELL_MIX_PARS}`)
			.replace('#include <opaque_fragment>', `#include <opaque_fragment>\n${SHELL_MIX}`);
	});
	return uniforms;
}

/** What one frame needs. */
export interface CloudVolumeFrame {
	bodyObjects: Map<string, BodyObjects>;
	camera: PerspectiveCamera;
	/** The scene's direct sunlight and ambient light, linear. */
	sunLight: Color;
	ambient: Color;
	plan: CloudVolumePlan;
	/** Whether clouds draw at all. */
	showClouds: boolean;
	/** The ground's depth without the models on it, where the air's prepass ran this frame. */
	groundDepth: Texture | null;
	invalidate: () => void;
}

/** What the GPU affords the target, or null when it cannot draw it. */
export interface CloudVolumeSupport {
	/** The distance channel's type: float where it can filter. */
	depthType: TextureDataType;
}

export function cloudVolumeSupport(renderer: WebGLRenderer): CloudVolumeSupport | null {
	const ext = renderer.extensions;
	const float = ext.has('EXT_color_buffer_float');
	if (!float && !ext.has('EXT_color_buffer_half_float')) return null;
	const exact = float && ext.has('OES_texture_float_linear');
	return { depthType: exact ? FloatType : HalfFloatType };
}

function blueNoiseTexture(): DataTexture {
	const texture = new DataTexture(
		blueNoise(),
		BLUE_NOISE_SIZE,
		BLUE_NOISE_SIZE,
		RedFormat,
		FloatType
	);
	texture.minFilter = texture.magFilter = NearestFilter;
	texture.needsUpdate = true;
	return texture;
}

/** The relief of a cloud over `bo` in pixels ({@link horizonReliefPx}). 0
 *  where `bo` has no volume or it is hidden. */
function volumeReliefPx(bo: BodyObjects, projScale: number): number {
	if (!hasCloudVolume(bo) || !bo.mesh!.visible || !bo.clouds!.mesh.visible) return 0;
	const altKm = (bo.cachedDist - bo.radiusScene) / kmToScene(1);
	return horizonReliefPx(altKm, bo.atmosphere!.surfaceRadiusKm, projScale);
}

/** Whether the volume of `bo` wants the heights of the cloud tops: from a
 *  little before it starts, and while `held`, until a little after it ends. */
export function volumeWantsHeights(bo: BodyObjects, projScale: number, held: boolean): boolean {
	return volumeReliefPx(bo, projScale) >= VOLUME_FROM_PX * (held ? 0.25 : 0.5);
}

/** Whether `bo` gets the volume: a weather layer of its own, not a deck. */
export function hasCloudVolume(bo: BodyObjects): boolean {
	return (
		!!bo.mesh &&
		!!bo.clouds?.tiles &&
		!!bo.clouds.material.map &&
		!!bo.eclipseShadow &&
		!!bo.atmosphere &&
		!bo.atmosphere.params.referenceAltitudeKm
	);
}

/** The body's height map, as the weather map takes it. */
function groundOf(bo: BodyObjects, radiusKm: number): WeatherGround {
	const meta = bo.displacementMeta;
	if (!bo.displacementMap || !meta) return { map: null, scaleKm: 0, biasKm: 0 };
	return {
		map: bo.displacementMap,
		scaleKm: meta.scale_km,
		biasKm: meta.bias_km - (meta.absolute_radius ? radiusKm : 0)
	};
}

const _inverse = new Matrix4();
const _toBody = new Matrix3();
const _camRel = new Vector3();
const _sun = new Vector3();
const _forward = new Vector3();
const _spin = new Quaternion();

export class CloudVolume {
	/** The composite, in the scene for as long as the volume lives. */
	readonly composite: Mesh;
	private readonly renderer: WebGLRenderer;
	private readonly support: CloudVolumeSupport;
	private readonly compositeMaterial: ShaderMaterial;
	/** Baked when a body first takes the volume. */
	private noise: CloudNoise | null = null;
	private readonly blue = blueNoiseTexture();
	private readonly scene = new Scene();
	private readonly quadCamera = new OrthographicCamera();
	private plan: CloudVolumePlan | null = null;
	private march: ShaderMaterial | null = null;
	private marchMesh: Mesh | null = null;
	/** What one pass draws, and the average that the composite takes. */
	private drawn: WebGLRenderTarget | null = null;
	private target: WebGLRenderTarget | null = null;
	private history: CloudHistory | null = null;
	private weather: CloudWeather | null = null;
	private shadow: {
		target: WebGLRenderTarget;
		material: ShaderMaterial;
		scene: Scene;
		sun: Vector3;
		/** The weather map's version it was drawn from. */
		version: number;
	} | null = null;
	private tint: { body: BodyObjects; uniforms: SunTransmittanceUniforms } | null = null;
	/** The body the volume draws over. */
	private body: BodyObjects | null = null;
	/** Passes at this pose, and in all. */
	private pass = 0;
	private passes = 0;
	private readonly pose: number[] = [];
	private readonly tolerance: number[] = [];
	private readonly lastPose: number[] = [];
	private readonly offset: [number, number] = [0, 0];
	private readonly reversed = isReversedDepth();

	constructor(renderer: WebGLRenderer, support: CloudVolumeSupport) {
		this.renderer = renderer;
		this.support = support;
		this.compositeMaterial = new ShaderMaterial({
			vertexShader: FULLSCREEN_VERTEX,
			fragmentShader: compositeFragment(),
			uniforms: {
				uColor: { value: null },
				uDepth: { value: null },
				uResolution: { value: new Vector2(1, 1) },
				uMarchTexel: { value: new Vector2(1, 1) },
				uLens: { value: new Vector4() },
				uScenePerKm: { value: kmToScene(1) },
				uCameraNear: { value: 1 },
				uCameraFar: { value: 2 },
				uViewToBody: { value: new Matrix3() },
				uCamQ: { value: new Vector3() },
				uCamAlt: { value: 0 },
				uRadius: { value: 1 },
				uLift: { value: 0 }
			},
			transparent: true,
			depthTest: true,
			depthWrite: false,
			blending: CustomBlending,
			blendEquation: AddEquation,
			blendSrc: OneFactor,
			blendDst: OneMinusSrcAlphaFactor
		});
		this.composite = fullscreen(this.compositeMaterial);
		// After the flat cloud shell (1), before the air's shell (2).
		this.composite.renderOrder = 1.5;
		this.composite.visible = false;
	}

	/** Per frame, before the scene draws: march the clouds of the body under the camera. */
	update(frame: CloudVolumeFrame): void {
		const { camera, plan } = frame;
		const body = frame.showClouds ? this.pick(frame.bodyObjects, camera) : null;
		if (body?.bo !== this.body) this.release();
		if (!body) {
			this.composite.visible = false;
			return;
		}
		const { bo, share } = body;
		this.body = bo;
		this.ensurePlan(plan);
		const node = bo.clouds!;

		const march = this.march!;
		const u = march.uniforms;
		const radiusKm = bo.atmosphere!.surfaceRadiusKm;
		const mesh = bo.mesh!;
		mesh.updateWorldMatrix(true, false);
		camera.updateMatrixWorld();
		// The radius every geometry of the mesh is built at, the terrain window's too.
		const sphere = kmToScene(effectiveRadiusKm(bo.body.data));
		_inverse.copy(mesh.matrixWorld).invert();
		_toBody.setFromMatrix4(_inverse).multiplyScalar(radiusKm / sphere);
		_camRel
			.setFromMatrixPosition(camera.matrixWorld)
			.sub(_sun.setFromMatrixPosition(mesh.matrixWorld));
		const camQ = (u.uCamQ.value as Vector3).copy(_camRel).applyMatrix3(_toBody);
		const camAlt = camQ.length() - radiusKm;
		this.sizeTarget(plan, camAlt);
		(u.uToBody.value as Matrix3).copy(_toBody).multiplyScalar(kmToScene(1));
		u.uCamAlt.value = camAlt;
		u.uRadius.value = radiusKm;
		(u.uSunQ.value as Vector3)
			.copy(getEclipseSceneUniforms().uSunDir.value)
			.applyMatrix3(u.uToBody.value as Matrix3)
			.normalize();
		(u.uCamWorld.value as Vector3).setFromMatrixPosition(camera.matrixWorld);
		(u.uSunLight.value as Vector3).set(frame.sunLight.r, frame.sunLight.g, frame.sunLight.b);
		(u.uAmbient.value as Vector3).set(frame.ambient.r, frame.ambient.g, frame.ambient.b);
		u.uEclipseSelfPos = bo.eclipseShadow!.uEclipseSelfPos;
		u.uOccluders = bo.eclipseShadow!.uOccluders;
		u.uOccluderCount = bo.eclipseShadow!.uOccluderCount;
		this.bindTint(bo, radiusKm);

		const weather = this.weather!;
		const nadir = _sun.copy(camQ).normalize();
		const ground = groundOf(bo, radiusKm);
		weather.update(
			this.renderer,
			node,
			nadir,
			weatherHalfAngle(camAlt, radiusKm),
			node.material.map!,
			ground,
			node.model
		);
		u.uWeather.value = weather.target.texture;
		u.uGround.value = ground.map ?? weather.flat;
		u.uGroundScale.value = ground.map ? ground.scaleKm : 0;
		u.uGroundBias.value = ground.map ? ground.biasKm : 0;
		setDefine(march, 'CLOUD_MODEL', !!weather.aux);
		setDefine(this.shadow!.material, 'CLOUD_MODEL', !!weather.aux);
		u.uLayers.value = weather.aux?.textures[0] ?? null;
		u.uWinds.value = weather.aux?.textures[1] ?? null;
		u.uWindMs.value = node.model?.windMs ?? 0;
		u.uWeatherAxes.value = weather.frame.axes;
		u.uWeatherTan.value = weather.frame.tan;
		u.uWeatherTexelKm.value = (2 * weather.frame.tan * radiusKm) / plan.weather;
		u.uTier.value = node.material.map;
		const topKm = cloudTopKm(node);
		u.uTierTop.value = topKm ? node.tops!.texture : null;
		u.uTopKm.value = topKm;
		u.uCloudTierGrey.value = cloudTierGrey(node);

		this.bindDepth(bo, camera, frame.groundDepth);
		this.setView(camera);
		this.castShadow(node, share);
		this.bindNight(bo, radiusKm);

		if (!this.samePose(bo)) this.pass = 0;
		if (this.pass < plan.passes) {
			this.run(plan.passes);
			this.pass++;
			if (this.pass < plan.passes) frame.invalidate();
		}
		this.attachAir(bo, share);

		// The shell draws the cross-fade while it shows; past the band the composite draws alone.
		const whole = share >= 1;
		const mix = shellMix(node.material);
		mix.uCloudVolumeColor.value = this.target!.textures[0];
		mix.uCloudVolumeTexel.value.copy(this.compositeMaterial.uniforms.uMarchTexel.value);
		mix.uCloudVolumeResolution.value.copy(this.compositeMaterial.uniforms.uResolution.value);
		mix.uCloudVolumeShare.value = share;
		setDefine(node.material, 'CLOUD_VOLUME_MIX', true);
		node.material.visible = !whole;
		this.composite.visible = whole;
	}

	/** The nearest body with a volume, and its share, when it has one. */
	private pick(
		bodyObjects: Map<string, BodyObjects>,
		camera: PerspectiveCamera
	): { bo: BodyObjects; share: number } | null {
		let best: { bo: BodyObjects; share: number } | null = null;
		let bestAlt = Infinity;
		const projScale =
			this.renderer.domElement.clientHeight / (2 * Math.tan((camera.fov * Math.PI) / 360));
		for (const bo of bodyObjects.values()) {
			// A snapshot of the older set has no heights: the flat shell draws it.
			if (!bo.clouds?.heightKm) continue;
			const share = volumeShare(volumeReliefPx(bo, projScale));
			const altKm = (bo.cachedDist - bo.radiusScene) / kmToScene(1);
			if (share > 0 && altKm < bestAlt) {
				bestAlt = altKm;
				best = { bo, share };
			}
		}
		return best;
	}

	private ensurePlan(plan: CloudVolumePlan): void {
		const old = this.plan;
		this.plan = plan;
		if (
			old?.steps === plan.steps &&
			old.lightSteps === plan.lightSteps &&
			old.weather === plan.weather &&
			old.divisor === plan.divisor &&
			old.passes === plan.passes
		)
			return;
		this.pass = 0;
		this.noise ??= makeCloudNoise(this.renderer);
		this.march?.dispose();
		this.marchMesh?.geometry.dispose();
		if (this.marchMesh) this.scene.remove(this.marchMesh);
		this.weather?.dispose();
		this.weather = new CloudWeather(plan.weather);
		this.disposeShadow();
		this.dropTint();
		this.march = new ShaderMaterial({
			glslVersion: GLSL3,
			vertexShader: FULLSCREEN_VERTEX,
			fragmentShader: marchFragment(plan),
			uniforms: {
				...getEclipseSceneUniforms(),
				uPhysical: EXPOSURE_UNIFORMS.uPhysical,
				uEclipseSelfPos: { value: new Vector3() },
				uWeather: { value: null },
				uWeatherAxes: { value: new Matrix3() },
				uWeatherTan: { value: 1 },
				uWeatherTexelKm: { value: 1 },
				uTier: { value: null },
				uTierTop: { value: null },
				uTopKm: { value: 0 },
				uCloudTierGrey: { value: 0 },
				uBase: { value: this.noise.base },
				uDetail: { value: this.noise.detail },
				uScores: { value: this.noise.scores },
				uScoreRange: { value: new Vector2(...this.noise.scoreRange) },
				uDetailMean: { value: this.noise.detailMean },
				uNoise: { value: this.blue },
				uJitter: { value: 0 },
				uSubTexel: { value: new Vector2() },
				uTexel: { value: new Vector2() },
				uRayAxes: { value: new Matrix3() },
				uLens: { value: new Vector4() },
				uToBody: { value: new Matrix3() },
				uCamQ: { value: new Vector3() },
				uCamAlt: { value: 0 },
				uRadius: { value: 1 },
				uSunQ: { value: new Vector3() },
				uCamWorld: { value: new Vector3() },
				uScenePerKm: { value: kmToScene(1) },
				uTexelAngle: { value: 0 },
				uSunLight: { value: new Vector3() },
				uAmbient: { value: new Vector3() },
				uSceneDepth: { value: null },
				uGroundDepth: { value: null },
				uUseDepth: { value: 0 },
				uReversedDepth: { value: this.reversed ? 1 : 0 },
				uCameraNear: { value: 1 },
				uCameraFar: { value: 2 },
				uCamForward: { value: new Vector3() },
				uLayers: { value: null },
				uWinds: { value: null },
				uWindMs: { value: 0 },
				uNightMap: { value: null },
				uNightLod: { value: 0 },
				...NIGHT_LIGHT_UNIFORMS,
				uShineDir: { value: EMPTY_SHINE.dir },
				uShineLight: { value: EMPTY_SHINE.light },
				uShadowWarp: { value: SHADOW_WARP },
				uShadowSize: { value: plan.weather / SHADOW_SHARE },
				uGround: { value: null },
				uGroundScale: { value: 0 },
				uGroundBias: { value: 0 }
			},
			blending: NoBlending,
			depthTest: false,
			depthWrite: false
		});
		this.history?.dispose();
		this.history = new CloudHistory(
			this.renderer,
			this.march.uniforms as unknown as CloudView,
			this.support.depthType
		);
		this.marchMesh = fullscreen(this.march);
		this.scene.add(this.marchMesh);
		// The shadow shares the march's uniforms, so it follows every change to them.
		const material = new ShaderMaterial({
			glslVersion: GLSL3,
			vertexShader: FULLSCREEN_VERTEX,
			fragmentShader: shadowFragment(plan),
			uniforms: this.march.uniforms,
			depthTest: false,
			depthWrite: false
		});
		const scene = new Scene();
		scene.add(fullscreen(material));
		const size = plan.weather / SHADOW_SHARE;
		const target = new WebGLRenderTarget(size, size, {
			type: UnsignedByteType,
			depthBuffer: false,
			generateMipmaps: false,
			minFilter: LinearFilter,
			magFilter: LinearFilter
		});
		this.shadow = { target, material, scene, sun: new Vector3(), version: -1 };
	}

	/**
	 * Draw the ground's shadow when the weather map was remade or the Sun
	 * turned, and hand it to the ground (`cloud-shadow.ts`).
	 */
	private castShadow(node: CloudNode, share: number): void {
		const shadow = this.shadow!;
		const weather = this.weather!;
		const sun = this.march!.uniforms.uSunQ.value as Vector3;
		if (shadow.version !== weather.version || shadow.sun.angleTo(sun) > SHADOW_TURN) {
			shadow.version = weather.version;
			shadow.sun.copy(sun);
			const prevTarget = this.renderer.getRenderTarget();
			this.renderer.setRenderTarget(shadow.target);
			this.renderer.render(shadow.scene, this.quadCamera);
			this.renderer.setRenderTarget(prevTarget);
		}
		node.volumeShadow = {
			map: shadow.target.texture,
			axes: weather.frame.axes,
			tan: weather.frame.tan,
			warp: SHADOW_WARP,
			share
		};
	}

	/** The night lights under the cloud and the bodies that light it, from the ground's own. */
	private bindNight(bo: BodyObjects, radiusKm: number): void {
		const march = this.march!;
		const u = march.uniforms;
		const map = nightLightMap(bo.mesh!.material as MeshStandardMaterial);
		setDefine(march, 'CLOUD_NIGHT', !!map);
		u.uNightMap.value = map;
		const width = (map?.image as { width?: number } | undefined)?.width ?? 0;
		u.uNightLod.value = width
			? Math.max(Math.log2((NIGHT_SPREAD_KM * width) / (2 * Math.PI * radiusKm)), 0)
			: 0;
		const shine = bo.planetshine;
		u.uShineDir.value = shine ? shine.uShineDir.value : EMPTY_SHINE.dir;
		u.uShineLight.value = shine ? shine.uShineLight.value : EMPTY_SHINE.light;
	}

	private disposeShadow(): void {
		this.shadow?.target.dispose();
		this.shadow?.material.dispose();
		this.shadow = null;
	}

	/** The target from CSS pixels, so its cost does not grow with the pixel
	 *  ratio, for a camera `camAlt` km high. */
	private sizeTarget(plan: CloudVolumePlan, camAlt: number): void {
		const canvas = this.renderer.domElement;
		const divisor = plan.divisor / marchReach(plan.reach, camAlt);
		const width = Math.max(Math.ceil(canvas.clientWidth / divisor), 1);
		const height = Math.max(Math.ceil(canvas.clientHeight / divisor), 1);
		if (this.drawn?.width === width && this.drawn.height === height) return;
		this.drawn?.dispose();
		this.drawn = cloudTarget(width, height, this.support.depthType);
		this.pass = 0;
	}

	/** The air's light at the clouds, from the body's own air. The body re-syncs it
	 *  with its other tints on a change of radii or season. */
	private bindTint(bo: BodyObjects, radiusKm: number): void {
		if (this.tint?.body === bo) return;
		this.dropTint();
		const atmosphere = bo.atmosphere!;
		const uniforms = sunTransmittanceUniforms(
			atmosphere.params,
			kmToScene(radiusKm),
			radiusKm,
			bo.eclipseShadow!,
			atmosphere,
			1 + TINT_ALTITUDE_KM / radiusKm
		);
		Object.assign(this.march!.uniforms, uniforms);
		(bo.sunTint ??= []).push(uniforms);
		this.tint = { body: bo, uniforms };
	}

	private dropTint(): void {
		const tint = this.tint;
		this.tint = null;
		const list = tint?.body.sunTint;
		if (!tint || !list) return;
		const i = list.indexOf(tint.uniforms);
		if (i >= 0) list.splice(i, 1);
	}

	/** The scene's depth and the ground's, where the air's prepass drew them this frame. */
	private bindDepth(bo: BodyObjects, camera: PerspectiveCamera, ground: Texture | null): void {
		const u = this.march!.uniforms;
		const air = bo.atmosphere!.material.uniforms;
		const inside = !!ground && air.uUseDepth?.value > 0.5;
		u.uUseDepth.value = inside ? 1 : 0;
		u.uSceneDepth.value = inside ? (air.uSceneDepth.value as Texture) : null;
		u.uGroundDepth.value = inside ? ground : null;
		u.uCameraNear.value = camera.near;
		u.uCameraFar.value = camera.far;
		(u.uCamForward.value as Vector3).copy(camera.getWorldDirection(_forward));
	}

	private setView(camera: PerspectiveCamera): void {
		const p = camera.projectionMatrix.elements;
		const lens = [1 / p[0], 1 / p[5], p[8], p[9]];
		const u = this.march!.uniforms;
		const target = this.drawn!;
		(u.uLens.value as Vector4).fromArray(lens);
		(u.uRayAxes.value as Matrix3).setFromMatrix4(camera.matrixWorld);
		(u.uTexel.value as Vector2).set(1 / target.width, 1 / target.height);
		u.uTexelAngle.value = (2 * Math.atan(1 / p[5])) / target.height;
		const c = this.compositeMaterial.uniforms;
		(c.uLens.value as Vector4).fromArray(lens);
		this.renderer.getDrawingBufferSize(c.uResolution.value as Vector2);
		c.uCameraNear.value = camera.near;
		c.uCameraFar.value = camera.far;
		(c.uViewToBody.value as Matrix3).multiplyMatrices(
			u.uToBody.value as Matrix3,
			u.uRayAxes.value as Matrix3
		);
		(c.uCamQ.value as Vector3).copy(u.uCamQ.value as Vector3);
		c.uCamAlt.value = u.uCamAlt.value;
		c.uRadius.value = u.uRadius.value;
		c.uLift.value = depthLift(u.uCamAlt.value as number);
	}

	/** Give the body's air the clouds, to split its march at them. */
	private attachAir(bo: BodyObjects, share: number): void {
		const material = bo.atmosphere!.material;
		const u = material.uniforms;
		// A new quality config replaces the defines.
		setDefine(material, 'ATMO_CLOUD_DEPTH', true);
		u.uCloudColor ??= { value: null };
		u.uCloudDepth ??= { value: null };
		u.uCloudResolution ??= { value: new Vector2() };
		u.uCloudWeight ??= { value: 0 };
		u.uCloudKmPerRadius ??= { value: 1 };
		u.uCloudColor.value = this.target!.textures[0];
		u.uCloudDepth.value = this.target!.textures[1];
		(u.uCloudResolution.value as Vector2).copy(this.compositeMaterial.uniforms.uResolution.value);
		u.uCloudWeight.value = share;
		u.uCloudKmPerRadius.value = bo.atmosphere!.planetRadiusKm;
	}

	/**
	 * Whether the target holds this pose. If not, it takes it. The pose is what
	 * the march reads: the camera and the Sun in the body's frame, the view, the
	 * lights (night lights and shiners too), the weather map, and the terrain
	 * the march stops at.
	 */
	private samePose(bo: BodyObjects): boolean {
		const u = this.march!.uniforms;
		const pose = this.pose;
		const tol = this.tolerance;
		pose.length = 0;
		tol.length = 0;
		const add = (value: number, limit: number) => {
			pose.push(value);
			tol.push(limit);
		};
		const texel = u.uTexelAngle.value as number;
		const moveKm = POSE_MOVE * texel * Math.max((u.uCamAlt.value as number) - SLAB_TOP_KM, 1);
		const turn = POSE_TURN * texel;
		for (const v of (u.uCamQ.value as Vector3).toArray()) add(v, moveKm);
		for (const v of (u.uRayAxes.value as Matrix3).elements) add(v, turn);
		for (const v of bo.mesh!.getWorldQuaternion(_spin).toArray()) add(v, turn);
		for (const v of (u.uSunQ.value as Vector3).toArray()) add(v, turn);
		for (const v of (u.uLens.value as Vector4).toArray()) add(v, 1e-9);
		for (const v of [
			...(u.uSunLight.value as Vector3).toArray(),
			...(u.uAmbient.value as Vector3).toArray()
		])
			add(v, POSE_LIGHT * Math.abs(v) + 1e-9);
		add(EXPOSURE_UNIFORMS.uPhysical.value ? 1 : 0, 0);
		add(this.weather!.version, 0);
		add((u.uNightMap.value as Texture | null)?.id ?? -1, 0);
		add(u.uNightLod.value as number, 0);
		for (const v of u.uShineDir.value as Vector4[]) for (const x of v.toArray()) add(x, turn);
		for (const v of u.uShineLight.value as Vector3[])
			for (const x of v.toArray()) add(x, POSE_LIGHT * Math.abs(x) + 1e-9);
		add(u.uUseDepth.value as number, 0);
		if (u.uUseDepth.value) {
			add(bo.mesh!.geometry.id, 0);
			add(bo.displacementMap?.id ?? -1, 0);
			const relief = bo.reliefTiles?.chain.uniforms;
			if (relief) {
				for (const w of relief.window.value) add(w.x + 64 * (w.y + 64 * (w.z + 64 * w.w)), 0);
				for (const bits of relief.loaded.value) add(bits, 0);
			}
		}
		const last = this.lastPose;
		let same = last.length === pose.length;
		for (let i = 0; same && i < pose.length; i++) same = Math.abs(pose[i] - last[i]) <= tol[i];
		if (!same) {
			last.length = 0;
			last.push(...pose);
		}
		return same;
	}

	private run(passes: number): void {
		const u = this.march!.uniforms;
		const pass = this.passes++ % passes;
		subTexel(pass, passes, this.offset);
		(u.uSubTexel.value as Vector2).set(this.offset[0], this.offset[1]);
		u.uJitter.value = passJitter(pass, passes);
		const renderer = this.renderer;
		const prevTarget = renderer.getRenderTarget();
		const prevAutoClear = renderer.autoClear;
		renderer.autoClear = false;
		renderer.setRenderTarget(this.drawn);
		renderer.render(this.scene, this.quadCamera);
		renderer.setRenderTarget(prevTarget);
		renderer.autoClear = prevAutoClear;

		this.target = this.history!.add(this.drawn!, AVERAGE_PASSES);
		const c = this.compositeMaterial.uniforms;
		c.uColor.value = this.target.textures[0];
		c.uDepth.value = this.target.textures[1];
		(c.uMarchTexel.value as Vector2).set(1 / this.target.width, 1 / this.target.height);
	}

	/** Give the flat shell and the air of the last body back their own look. */
	private release(): void {
		const bo = this.body;
		this.body = null;
		this.pass = 0;
		this.lastPose.length = 0;
		this.history?.clear();
		this.dropTint();
		if (this.shadow) this.shadow.version = -1;
		if (!bo) return;
		if (bo.clouds) {
			bo.clouds.volumeShadow = undefined;
			bo.clouds.material.visible = true;
			setDefine(bo.clouds.material, 'CLOUD_VOLUME_MIX', false);
		}
		if (bo.atmosphere) setDefine(bo.atmosphere.material, 'ATMO_CLOUD_DEPTH', false);
	}

	dispose(): void {
		this.release();
		this.composite.parent?.remove(this.composite);
		this.composite.geometry.dispose();
		this.compositeMaterial.dispose();
		this.march?.dispose();
		this.marchMesh?.geometry.dispose();
		this.drawn?.dispose();
		this.history?.dispose();
		this.weather?.dispose();
		this.disposeShadow();
		this.noise?.dispose();
		this.blue.dispose();
	}
}
