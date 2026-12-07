#version 330 core
in vec2 vUv;
out vec4 fragColor;
uniform sampler2D uTex;
uniform vec2 uTexSize;
uniform float uTime;
uniform vec4 uParams;
uniform float uMix;

// __CUSTOM_FX_CODE__

void main() {
    // 自定义函数接收完整图像坐标。异常值回退到输入 RGB，Alpha 始终直通。
    vec4 base = texture(uTex, vUv);
    vec3 fx = applyCustomFx(uTex, vUv, uTexSize, uTime, uParams);
    if (any(isnan(fx)) || any(isinf(fx))) fx = base.rgb;
    fragColor = vec4(clamp(mix(base.rgb, fx, uMix), 0.0, 1.0), base.a);
}
