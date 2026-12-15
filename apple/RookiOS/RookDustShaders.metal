#include <metal_stdlib>
using namespace metal;

struct RookDustPoint {
    float2 positionNDC;
    float pointSize;
    float bloomSize;
    float4 color;
    float bloomAlpha;
};

struct RookDustOut {
    float4 position [[position]];
    float pointSize [[point_size]];
    float4 color;
};

vertex RookDustOut rookDustBloomVertex(
    const device RookDustPoint *points [[buffer(0)]],
    uint vid [[vertex_id]]
) {
    RookDustPoint p = points[vid];
    RookDustOut out;
    out.position = float4(p.positionNDC, 0.0, 1.0);
    out.pointSize = p.bloomSize;
    out.color = float4(p.color.rgb, p.color.a * p.bloomAlpha);
    return out;
}

fragment float4 rookDustBloomFragment(
    RookDustOut in [[stage_in]],
    float2 pointCoord [[point_coord]]
) {
    float2 centered = pointCoord - float2(0.5);
    float distSq = dot(centered, centered) * 4.0;
    if (distSq >= 1.0) {
        discard_fragment();
    }
    // Soft warm Gaussian-like bloom falloff.
    float falloff = exp(-distSq * 3.8) * (1.0 - distSq);
    return float4(in.color.rgb, in.color.a * falloff);
}

vertex RookDustOut rookDustCoreVertex(
    const device RookDustPoint *points [[buffer(0)]],
    uint vid [[vertex_id]]
) {
    RookDustPoint p = points[vid];
    RookDustOut out;
    out.position = float4(p.positionNDC, 0.0, 1.0);
    out.pointSize = p.pointSize;
    out.color = p.color;
    return out;
}

fragment float4 rookDustCoreFragment(
    RookDustOut in [[stage_in]],
    float2 pointCoord [[point_coord]]
) {
    float2 centered = pointCoord - float2(0.5);
    float dist = length(centered) * 2.0;
    if (dist >= 1.0) {
        discard_fragment();
    }
    // Crisp anti-aliased gold grain with a slightly warmer/brighter inner spark.
    float edge = 1.0 - smoothstep(0.45, 1.0, dist);
    float hotCore = exp(-dist * dist * 4.5) * 0.28;
    float3 rgb = min(float3(1.0), in.color.rgb + float3(1.0, 0.96, 0.85) * hotCore);
    return float4(rgb, in.color.a * edge);
}
