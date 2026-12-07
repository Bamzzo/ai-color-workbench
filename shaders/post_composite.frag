#version 330 core
#ifndef WEB_PREVIEW
#define POST_FX
#endif
in vec2 vUv;
out vec4 fragColor;
uniform sampler2D uImage;
uniform sampler2D uGraded;
uniform sampler2D uBloom;
uniform float uBloomAmt;
#ifdef POST_FX
uniform vec4 uTa;
uniform vec2 uTexSize;
uniform float uImageAspect;
const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);

float gradeLuma(vec2 uv) {
    return dot(texture(uGraded, uv).rgb, LUMA);
}

vec3 stylize(vec2 uv, vec3 rgb, out float ink) {
    ink = 0.0;
    if (uTa.x > 0.01) {
        // 按亮度分段，并在台阶内用 smoothstep 过渡，避免纯量化造成突兀断层。
        float y = dot(rgb, LUMA);
        float bands = mix(10.0, 3.0, uTa.x / 100.0);
        float level = y * bands;
        // The lowest plateau retains a positive representative for nonblack colors.
        float quantized = (floor(level) + 0.25
            + smoothstep(0.55, 0.85, fract(level))) / bands;
        vec3 cel = clamp(rgb * (min(1.0, quantized) / max(y, 1e-4)), 0.0, 1.0);
        rgb = mix(rgb, cel, smoothstep(0.0, 15.0, uTa.x));
    }
    if (uTa.y > 0.01) {
        // Sobel 邻域步长按目标分辨率归一化，使不同图像尺寸下的描边尺度接近。
        vec2 stepUv = clamp(min(uTexSize.x, uTexSize.y) / 900.0, 1.0, 3.0) / uTexSize;
        vec2 x = vec2(stepUv.x, 0.0);
        vec2 y = vec2(0.0, stepUv.y);
        float tl = gradeLuma(uv - x + y);
        float tr = gradeLuma(uv + x + y);
        float bl = gradeLuma(uv - x - y);
        float br = gradeLuma(uv + x - y);
        float gx = tr + br - tl - bl + 2.0 * (gradeLuma(uv + x) - gradeLuma(uv - x));
        float gy = tl + tr - bl - br + 2.0 * (gradeLuma(uv + y) - gradeLuma(uv - y));
        float strength = uTa.y / 100.0;
        float threshold = mix(0.38, 0.11, strength);
        // 梯度越过强度相关阈值后，按边缘强度混入深色描边。
        ink = strength * smoothstep(threshold, threshold + 0.18, length(vec2(gx, gy)));
        rgb = mix(rgb, vec3(0.08, 0.07, 0.09), ink);
    }
    return rgb;
}
#endif

vec3 styleAndBloom(vec2 uv, out float ink) {
    vec3 rgb = texture(uGraded, uv).rgb;
#ifdef POST_FX
    rgb = stylize(uv, rgb, ink);
#else
    ink = 0.0;
#endif
    if (uBloomAmt > 0.001) {
        // 将暖调模糊高光层叠到已完成色阶与描边的底图。
        rgb += 0.85 * uBloomAmt * vec3(1.05, 0.98, 0.92) * texture(uBloom, uv).rgb;
    }
    return rgb;
}

#ifdef WEB_PREVIEW
in vec2 vScreenUv;
uniform float uSplitRatio;
uniform int uCompareMode;
#endif

void main() {
#ifdef WEB_PREVIEW
    if (any(lessThan(vUv, vec2(0.0))) || any(greaterThan(vUv, vec2(1.0)))) {
        fragColor = vec4(0.0);
        return;
    }
    if (uCompareMode == 2 || (uCompareMode == 1 && vScreenUv.x < uSplitRatio)) {
        vec4 src = texture(uImage, vUv);
        fragColor = src;
        return;
    }
#endif
    float centerInk;
    vec3 rgb = styleAndBloom(vUv, centerInk);
#ifdef POST_FX
    if (uTa.z > 0.01) {
        // 相对位移随半径平方增长，中心保留锐度，边缘偏移完成风格化后的红蓝通道。
        vec2 d = vUv - vec2(0.5);
        float r2 = dot(d, d);
        vec2 off = d * r2 * (uTa.z / 100.0) * 0.022;
        float redInk, blueInk;
        vec3 redSide = styleAndBloom(clamp(vUv + off, 0.0, 1.0), redInk);
        vec3 blueSide = styleAndBloom(clamp(vUv - off, 0.0, 1.0), blueInk);
        // 中心或偏移位置落到墨线上时压低通道位移，避免在轮廓两侧复制出彩色边线。
        float uninked = 1.0 - smoothstep(0.0, 0.5, max(centerInk, max(redInk, blueInk)));
        rgb.rb = mix(rgb.rb, vec2(redSide.r, blueSide.b), uninked);
    }
    if (uTa.w > 0.0) {
        // 依据归一化后的径向距离衰减四角，uImageAspect 校正非方形图像。
        vec2 p = (vUv - 0.5) * vec2(uImageAspect, 1.0);
        rgb *= 1.0 - (uTa.w / 100.0) * 0.72 * smoothstep(0.32, 0.95, length(p));
    }
#endif
    // 两端均保留原图 Alpha，空间特效只改变 RGB。
    fragColor = vec4(rgb, texture(uImage, vUv).a);
}
