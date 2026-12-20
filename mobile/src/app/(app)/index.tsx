/** Sessions to count: those in progress, then planned ones that can be started. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { router } from 'expo-router';
import type { ReactNode } from 'react';
import { Alert, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { ApiError, type InventorySession } from '@/api/client';
import { sessionTitle } from '@/api/format';
import { useApi, useAuth } from '@/auth/auth-context';
import { Button, Message, SectionTitle, styles as ui } from '@/components/ui';
import { colors, radius } from '@/theme';

function SessionCard({ session, onPress, action }: { session: InventorySession; onPress?: () => void; action?: ReactNode }) {
  return (
    <Pressable
      accessibilityRole={onPress ? 'button' : undefined}
      onPress={onPress}
      disabled={!onPress}
      style={[ui.card, onPress && styles.activeCard]}>
      <Text style={ui.title}>{sessionTitle(session)}</Text>
      <Text style={ui.sub}>
        {session.assets_count} assets · {session.responsible_person?.name ?? 'No responsible person'}
      </Text>
      {action}
    </Pressable>
  );
}

export default function SessionsScreen() {
  const api = useApi();
  const { connection, signOut } = useAuth();
  const queryClient = useQueryClient();
  const active = useQuery({ queryKey: ['sessions', 'Active'], queryFn: () => api.sessions('Active') });
  const planned = useQuery({ queryKey: ['sessions', 'New'], queryFn: () => api.sessions('New') });
  const start = useMutation({
    mutationFn: (id: string) => api.start(id),
    onSuccess: (session) => {
      queryClient.invalidateQueries({ queryKey: ['sessions'] });
      router.push({ pathname: '/session/[id]', params: { id: session.id } });
    },
    onError: (e) => Alert.alert("Couldn't start the session", e instanceof ApiError ? e.message : String(e)),
  });

  const refreshing = active.isFetching || planned.isFetching;
  const error = active.error ?? planned.error;
  const confirmSignOut = () =>
    Alert.alert('Sign out?', 'This phone stops counting until someone signs in again.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Sign out', style: 'destructive', onPress: () => signOut() },
    ]);

  return (
    <ScrollView
      contentContainerStyle={styles.content}
      refreshControl={
        <RefreshControl
          refreshing={refreshing}
          tintColor={colors.accent}
          onRefresh={() => queryClient.invalidateQueries({ queryKey: ['sessions'] })}
        />
      }>
      <Text style={ui.sub}>
        {connection?.organization} · {connection?.userEmail ?? `key "${connection?.deviceName}"`}
      </Text>
      {error ? <Message text={error instanceof ApiError ? error.message : 'Could not load the sessions.'} /> : null}

      <SectionTitle>In progress</SectionTitle>
      {active.data?.items.length ? (
        active.data.items.map((session) => (
          <SessionCard
            key={session.id}
            session={session}
            onPress={() => router.push({ pathname: '/session/[id]', params: { id: session.id } })}
            action={<Text style={styles.continue}>Continue counting →</Text>}
          />
        ))
      ) : (
        <Text style={ui.sub}>{active.isLoading ? 'Loading…' : 'No session is being counted.'}</Text>
      )}

      <SectionTitle>Planned</SectionTitle>
      {planned.data?.items.length ? (
        planned.data.items.map((session) => (
          <SessionCard
            key={session.id}
            session={session}
            action={
              <View style={{ marginTop: 8 }}>
                <Button
                  title="Start"
                  kind="secondary"
                  busy={start.isPending && start.variables === session.id}
                  onPress={() => start.mutate(session.id)}
                />
              </View>
            }
          />
        ))
      ) : (
        <Text style={ui.sub}>{planned.isLoading ? 'Loading…' : 'No planned sessions.'}</Text>
      )}

      <View style={{ marginTop: 24 }}>
        <Button title="Sign out" kind="plain" onPress={confirmSignOut} />
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { padding: 16, gap: 10 },
  activeCard: { borderWidth: 2, borderColor: colors.accent, borderRadius: radius.medium },
  continue: { color: colors.accent, fontSize: 14, fontWeight: '600', marginTop: 4 },
});
