#version 330 core
in vec2 vUv;
out vec4 fragColor;
uniform sampler2D uTex;
uniform vec2 uDirection;
uniform float uTexelScale;

void main() {
    // 对称 9-tap 高斯核只采样中心及两侧各四点，水平/垂直方向由 uDirection 分开执行。
    const float weights[5] = float[5](0.227027, 0.1945948, 0.1216216, 0.054054, 0.016216);
    // 以纹理尺寸归一化采样步长，uTexelScale 控制模糊半径并可在半分辨率缓冲上复用。
    vec2 stepUv = uDirection * uTexelScale / vec2(textureSize(uTex, 0));
    vec3 sum = vec3(0.0);
    float weightSum = 0.0;
    for (int i = -4; i <= 4; ++i) {
        // 高斯核关于中心对称，因此正负偏移共享同一组权重。
        float weight = weights[abs(i)];
        sum += weight * texture(uTex, vUv + float(i) * stepUv).rgb;
        weightSum += weight;
    }
    // 归一化权重和，保证模糊主要重新分布能量，不整体改变亮度。
    fragColor = vec4(sum / weightSum, 1.0);
}
