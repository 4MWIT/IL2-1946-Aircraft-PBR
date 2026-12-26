// Values follow the material modes in gl_runtime.cpp.
#ifndef AIRCRAFT_MIP_BIAS
#define AIRCRAFT_MIP_BIAS 0.0
#endif
uniform int aircraft_surface_mode;
uniform sampler2D aircraft_part_mask;
varying vec3 aircraft_view_pos;
varying float aircraft_instanced;

vec3 aircraft_direct(vec3 incoming, vec3 normal)
{
#if AIRCRAFT_FAST
  return getReflectedDirectLight(incoming, aircraft_sun, normal);
#else
  return getReflectedDirectLight(normal, incoming);
#endif
}

vec3 aircraft_ambient(vec3 incoming, vec3 normal)
{
#if AIRCRAFT_FAST
  return getReflectedAmbientLight(incoming, normal);
#else
  return getReflectedAmbientLight(normal, incoming);
#endif
}
