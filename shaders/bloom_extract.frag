#version 330 core
in vec2 vUv;
out vec4 fragColor;
uniform sampler2D uTex;

void main() {
    // 先按 BT.709 亮度提取高光，再用 smoothstep 平滑阈值边缘，减少硬切产生的光斑轮廓。
    vec3 color = texture(uTex, vUv).rgb;
    float y = dot(color, vec3(0.2126, 0.7152, 0.0722));
    float mask = smoothstep(0.55, 0.82, y);
    // 将亮度遮罩乘入 RGB；模糊阶段直接累加这些已加权的颜色。
    fragColor = vec4(color * mask, mask);
}
