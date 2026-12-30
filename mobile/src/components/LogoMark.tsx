import React from "react";
import { Image, type ImageStyle, type StyleProp } from "react-native";

/**
 * Classic scales-of-justice brand mark rendered from a PNG asset — independent
 * of icon-font glyph mappings, so it renders identically on every OS.
 */
export default function LogoMark({ size = 32, style }: { size?: number; style?: StyleProp<ImageStyle> }) {
  return (
    <Image
      source={require("../../assets/logo-mark.png")}
      style={[{ width: size, height: size }, style]}
      resizeMode="contain"
      accessibilityLabel="Logo Yawoto"
    />
  );
}
