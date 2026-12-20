/**
 * The camera, reading QR codes and common barcodes. Asks for the camera
 * permission when needed. The same code is reported once, not on every frame:
 * it can be scanned again after it has left the view for a moment.
 */
import { CameraView, useCameraPermissions, type BarcodeScanningResult } from 'expo-camera';
import { useRef } from 'react';
import { StyleSheet, Text, View } from 'react-native';

import { Button } from '@/components/ui';
import { colors, radius } from '@/theme';

const SAME_CODE_PAUSE_MS = 2500;

type Props = {
  onScan: (code: string) => void;
  /** While false, codes are ignored (e.g. while the last one is being saved). */
  active?: boolean;
  torch?: boolean;
  hint?: string;
};

export function Scanner({ onScan, active = true, torch = false, hint }: Props) {
  const [permission, requestPermission] = useCameraPermissions();
  const last = useRef<{ code: string; at: number }>({ code: '', at: 0 });

  if (!permission) return <View style={styles.box} />;
  if (!permission.granted) {
    return (
      <View style={[styles.box, styles.center]}>
        <Text style={styles.text}>The camera scans the QR labels on assets and locations.</Text>
        {permission.canAskAgain ? (
          <Button title="Allow camera" onPress={requestPermission} />
        ) : (
          <Text style={styles.text}>Allow the camera for this app in the phone&apos;s settings.</Text>
        )}
      </View>
    );
  }

  const handle = ({ data }: BarcodeScanningResult) => {
    const now = Date.now();
    const code = data.trim();
    const repeat = code === last.current.code && now - last.current.at < SAME_CODE_PAUSE_MS;
    last.current = { code, at: now };
    if (active && code && !repeat) onScan(code);
  };

  return (
    <View style={styles.box}>
      <CameraView
        style={StyleSheet.absoluteFill}
        facing="back"
        enableTorch={torch}
        barcodeScannerSettings={{ barcodeTypes: ['qr', 'datamatrix', 'code128', 'code39', 'ean13', 'ean8'] }}
        onBarcodeScanned={handle}
      />
      <View pointerEvents="none" style={styles.frame} />
      {hint ? <Text style={styles.hint}>{hint}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  box: {
    flex: 1,
    minHeight: 260,
    borderRadius: radius.large,
    overflow: 'hidden',
    backgroundColor: colors.surfaceRaised,
  },
  center: { alignItems: 'center', justifyContent: 'center', padding: 24, gap: 16 },
  text: { color: colors.text, fontSize: 15, textAlign: 'center', lineHeight: 22 },
  frame: {
    position: 'absolute',
    alignSelf: 'center',
    top: '20%',
    width: 200,
    height: 200,
    borderRadius: 18,
    borderWidth: 3,
    borderColor: colors.accent,
  },
  hint: {
    position: 'absolute',
    bottom: 14,
    alignSelf: 'center',
    color: colors.text,
    fontSize: 14,
    backgroundColor: 'rgba(15,17,21,0.7)',
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 12,
    overflow: 'hidden',
  },
});
