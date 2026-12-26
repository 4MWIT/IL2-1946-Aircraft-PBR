// Physical PBR (Home 3/3 in Remaster), using the host skin and the add-on's
// geometry mask. Older IL2GE versions do not provide authored ORM or normals.
void getAircraftTopPBR(vec3 albedo_corrected, vec3 ambient_incoming,
                       vec3 direct_incoming, out vec3 lit, out vec3 unlit)
{
  const vec3 lw = vec3(0.2126, 0.7152, 0.0722);
  const float default_roughness = 0.55;
  float spec_mat = length(pass_specular_amount) / sqrt(3.0);
  float airframe = max(aircraft_instanced, smoothstep(0.08, 0.24, spec_mat));
  bool masked = aircraft_surface_mode == 3;
  vec4 part = masked ? texture2D(aircraft_part_mask, pass_texcoord) : vec4(0.0, 1.0, 0.0, 0.0);
  float satin_metal = clamp(1.0 - dot(part, vec4(1.0)), 0.0, 1.0);

  vec3 raw_skin;
  float seam, wear, decal, soot, bright_metal;
  vec3 N = computePBRSurfaceNormal(mix(airframe, 1.0, satin_metal), raw_skin,
                                  seam, wear, decal, soot, bright_metal);
  float relief = dot(part, vec4(1.0, 1.0, 0.75, 0.22)) + satin_metal * 0.45;
  N = normalize(mix(normalize(pass_normal), N, relief));

  float roughness = mix(default_roughness, 0.82, soot);
  float metallic = 0.0;
  float clearcoat = 0.20 * (1.0 - soot) * (1.0 - seam);
  if (masked)
  {
    roughness = mix(0.85, dot(part, vec4(0.35, roughness, 0.60, 0.78)) + satin_metal * 0.45, airframe);
    metallic = (part.r + satin_metal) * airframe;
    clearcoat *= part.g * airframe;
  }
  roughness = clamp(roughness + seam * 0.05, 0.25, 0.95);
  metallic = clamp(metallic * (1.0 - decal) * (1.0 - soot), 0.0, 1.0);
  float local_ao = 1.0 - seam * mix(0.48, 0.12, satin_metal);

  vec3 dx = dFdx(N), dy = dFdy(N);
  float variance = min(0.5 * (dot(dx, dx) + dot(dy, dy)), 0.25);
  roughness = sqrt(clamp(roughness * roughness + variance, 0.025, 1.0));
  float cc_roughness = sqrt(clamp(0.35 * 0.35 + variance, 0.015, 1.0));

  vec3 V = normalize(-mat3(aircraft_view_to_world) * aircraft_view_pos);
  vec3 L = normalize(aircraft_sun);
  vec3 H = normalize(V + L);
  float nv = clamp(abs(dot(N, V)), 0.001, 1.0);
  float nl = clamp(dot(N, L), 0.0, 1.0);
  float nh = clamp(dot(N, H), 0.0, 1.0);
  float hv = clamp(dot(H, V), 0.0, 1.0);

  vec3 paint_direct = aircraft_direct(direct_incoming, N) * DIRECT_LIGHT_SCALE;
  vec3 paint_ambient = aircraft_ambient(ambient_incoming, N) * AMBIENT_LIGHT_SCALE * local_ao;
  vec3 lit_light = paintLightToWorkingSpace(paint_direct + paint_ambient);
  vec3 unlit_light = paintLightToWorkingSpace(paint_ambient);
  vec3 direct_work = paintLightToWorkingSpace(direct_incoming);

  vec3 f0 = mix(vec3(0.04), srgbToLinear(raw_skin), metallic);
  vec2 dfg_v = envBRDFApprox(roughness, nv);
  vec2 dfg_l = envBRDFApprox(roughness, nl);
  float E_v = dfg_v.x + dfg_v.y;
  float E_l = dfg_l.x + dfg_l.y;
  float E_avg = clamp(1.0 - 0.287 * roughness, 0.001, 0.999);
  vec3 F_avg = f0 + (vec3(1.0) - f0) * (1.0 / 21.0);
  vec3 F_ms = (F_avg * F_avg * E_avg) / max(vec3(1.0) - F_avg * (1.0 - E_avg), vec3(0.001));
  float f_ms = ((1.0 - E_v) * (1.0 - E_l)) / max(PBR_PI * (1.0 - E_avg), 0.0001);
  vec3 spec_base = pbrDistributionGGX(nh, roughness) * pbrVisibilitySmithGGXCorrelated(nv, nl, roughness) *
                   pbrFresnel(hv, f0) + f_ms * F_ms;
  vec3 F_ind_base = f0 * dfg_v.x + vec3(dfg_v.y) + F_ms * (1.0 - E_v);

  vec3 F_cc = pbrFresnel(hv, vec3(0.048));
  vec3 spec_cc = pbrDistributionGGX(nh, cc_roughness) * pbrVisibilitySmithGGXCorrelated(nv, nl, cc_roughness) *
                 F_cc * clearcoat;
  vec2 dfg_cc = envBRDFApprox(cc_roughness, nv);
  vec3 F_ind_cc = (vec3(0.048) * dfg_cc.x + vec3(dfg_cc.y)) * clearcoat;

  vec3 R = reflect(-V, N);
  vec3 ground = samplePBRGroundRadiance(ambient_incoming, direct_incoming);
  vec3 sky_base = samplePBRSky(R, roughness, direct_work, L, ambient_incoming);
  vec3 sky_cc = samplePBRSky(R, cc_roughness, direct_work, L, ambient_incoming);
  float horizon_base = mix(0.025, 0.30, roughness);
  float horizon_cc = mix(0.012, 0.14, cc_roughness);
  vec3 env_base = mix(ground, sky_base, smoothstep(-horizon_base, horizon_base, R.z));
  vec3 env_cc = mix(ground, sky_cc, smoothstep(-horizon_cc, horizon_cc, R.z));

#if USE_HDR
  vec3 albedo = clamp(albedo_corrected, 0.0, 1.0);
  const float direct_scale = 0.38;
  const float ibl_base_scale = 0.50;
  const float ibl_cc_scale = 0.68;
  const float scale_ref = 0.25;
#else
  vec3 albedo = srgbToLinear(albedo_corrected);
  const float direct_scale = 1.05;
  const float ibl_base_scale = 0.54;
  const float ibl_cc_scale = 0.70;
  const float scale_ref = 0.85;
#endif
  float grazing = pow(1.0 - nv, 3.0);
  float cc_view_f = 0.048 + 0.952 * pow(1.0 - nv, 5.0);
  float diffuse_energy = (1.0 - metallic) * (1.0 - clamp(dot(F_ind_base, lw), 0.0, 1.0)) *
                         (1.0 - cc_view_f * clearcoat);
  vec3 paint_lit = albedo * diffuse_energy * lit_light * 1.02;
  vec3 paint_unlit = albedo * diffuse_energy * unlit_light * 1.02;
  vec3 direct_reflection = (spec_base * (vec3(1.0) - F_cc * clearcoat) + spec_cc) * direct_work * nl * direct_scale;
  vec3 ambient_reflection = (env_base * F_ind_base * (vec3(1.0) - F_ind_cc) * ibl_base_scale +
                             env_cc * F_ind_cc * ibl_cc_scale) * local_ao;

  float ref_lit = max(dot(paintLightToWorkingSpace(direct_incoming + ambient_incoming), lw), 0.0001) * scale_ref;
  float ref_unlit = max(dot(paintLightToWorkingSpace(ambient_incoming), lw), 0.0001) * scale_ref;
  float reflection_weight = max(metallic, grazing);
  vec3 reflection_direct = softClampTopReflection(direct_reflection,
      ref_lit * mix(0.32, 0.68, metallic), ref_lit * mix(0.85, 1.65, metallic));
  vec3 reflection_ambient = softClampTopReflection(ambient_reflection,
      ref_lit * mix(0.32, 0.75, reflection_weight), ref_lit * mix(0.85, 1.75, reflection_weight));
  vec3 reflection_unlit = softClampTopReflection(ambient_reflection,
      ref_unlit * mix(0.45, 0.95, reflection_weight), ref_unlit * mix(1.05, 2.00, reflection_weight));
  lit = max(paint_lit + reflection_direct + reflection_ambient, vec3(0.0));
  unlit = max(paint_unlit + reflection_unlit, vec3(0.0));
#if !USE_HDR
  lit = linearToSrgb(lit);
  unlit = linearToSrgb(unlit);
#endif
}
