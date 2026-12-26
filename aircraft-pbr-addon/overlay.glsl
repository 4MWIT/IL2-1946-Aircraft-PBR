// An Overlay has its own UVs and alpha. Keep the diffuse color of the paint,
// and add a broad dielectric highlight from the same light as the airframe.
void aircraft_shade(vec4 tex, vec3 ambient, vec3 direct, inout vec3 lit, inout vec3 unlit)
{
  if (aircraft_surface_mode == 0)
    return;

  bool projected_shadow = !bool(IS_RENDER0) && pass_color.a < 0.999 &&
                          all(lessThan(pass_color.rgb, vec3(0.5)));
  if (projected_shadow)
    return;

  // Airframe chunks use higher material Ks (e.g. Gloss1D0o Ks=0.4) or
  // instanced VAObjectsN; never downgrade them to dielectric overlay even if
  // GL_POLYGON_OFFSET_FILL && GL_ALPHA_TEST leaks on an airframe draw.
  if (aircraft_surface_mode == 2 &&
      length(pass_specular_amount) / 1.73205 < 0.12 &&
      aircraft_instanced < 0.5)
  {
    vec3 N = normalize(pass_normal);
    vec3 V = normalize(-mat3(aircraft_view_to_world) * aircraft_view_pos);
    vec3 L = normalize(aircraft_sun);
    vec3 H = normalize(V + L);
    float nv = clamp(abs(dot(N, V)), 0.001, 1.0);
    float nl = max(dot(N, L), 0.0);
    float nh = max(dot(N, H), 0.0);
    const float roughness = 0.55;
    vec3 F = pbrFresnel(max(dot(H, V), 0.0), vec3(0.04));
    vec3 reflection = F * pbrDistributionGGX(nh, roughness) *
                      pbrVisibilitySmithGGXCorrelated(nv, nl, roughness) * nl * max(direct, vec3(0.0));
    reflection = min(reflection, max(direct, vec3(0.0)) * 0.08);
    unlit = tex.rgb * aircraft_ambient(ambient, N) * AMBIENT_LIGHT_SCALE;
    lit = unlit + tex.rgb * aircraft_direct(direct, N) * DIRECT_LIGHT_SCALE + reflection;
    return;
  }

  // The draw wrapper filters blended materials. Leave skin alpha to the
  // existing coverage test; it must not switch lighting within the airframe.
  getAircraftTopPBR(tex.rgb, ambient, direct, lit, unlit);
}
