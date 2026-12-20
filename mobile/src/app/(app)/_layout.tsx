import { Stack } from 'expo-router';

import { colors } from '@/theme';

export default function SignedInLayout() {
  return (
    <Stack
      screenOptions={{
        headerStyle: { backgroundColor: colors.background },
        headerTintColor: colors.text,
        contentStyle: { backgroundColor: colors.background },
      }}>
      <Stack.Screen name="index" options={{ title: 'Sessions' }} />
      <Stack.Screen name="session/[id]/index" options={{ title: 'Scanning' }} />
      <Stack.Screen name="session/[id]/location" options={{ title: 'Where are you counting?', presentation: 'modal' }} />
    </Stack>
  );
}
