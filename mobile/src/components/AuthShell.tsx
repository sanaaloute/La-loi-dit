import React, { useMemo } from "react";
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from "react-native";
import LogoMark from "./LogoMark";
import { SafeAreaView } from "react-native-safe-area-context";
import { serifFont, type ThemeColors } from "../theme";
import { useTheme } from "../theme-context";

/** Shared shell for the auth screens: brand header + scrollable card. */
export default function AuthShell({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  const { colors } = useTheme();
  const styles = useMemo(() => makeStyles(colors), [colors]);
  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === "ios" ? "padding" : undefined}
      >
        <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
          <View style={styles.brand}>
            <View style={styles.logo}>
              <LogoMark size={46} />
            </View>
            <Text style={styles.appName}>Yawoto</Text>
            <Text style={styles.tagline}>Le droit, cité à la source.</Text>
          </View>
          <View style={styles.card}>
            <Text style={styles.title}>{title}</Text>
            {subtitle ? <Text style={styles.subtitle}>{subtitle}</Text> : null}
            {children}
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const makeStyles = (colors: ThemeColors) => StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.surface },
  flex: { flex: 1 },
  scroll: { flexGrow: 1, justifyContent: "center", padding: 24 },
  brand: { alignItems: "center", marginBottom: 24 },
  logo: {
    width: 64,
    height: 64,
    borderRadius: 18,
    backgroundColor: "#102544",
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 12,
  },
  sparkBadge: {
    position: "absolute",
    top: -4,
    right: -4,
    width: 22,
    height: 22,
    borderRadius: 11,
    backgroundColor: "#7CC8FF",
    alignItems: "center",
    justifyContent: "center",
    borderWidth: 2,
    borderColor: colors.surface,
  },
  appName: { fontFamily: serifFont, fontSize: 26, fontWeight: "700", color: colors.ink },
  tagline: { fontFamily: serifFont, fontSize: 14, fontWeight: "600", color: colors.gold, marginTop: 2 },
  card: {
    backgroundColor: colors.surfaceElevated,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 16,
    padding: 20,
    gap: 14,
  },
  title: { fontSize: 18, fontWeight: "600", color: colors.ink },
  subtitle: { fontSize: 13, color: colors.muted, marginTop: -8 },
});
