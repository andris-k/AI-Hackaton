/** Pick the location being counted. Scanning a location's label does the same. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { ApiError } from '@/api/client';
import { useApi } from '@/auth/auth-context';
import { Message, styles as ui } from '@/components/ui';
import { colors, radius } from '@/theme';

export default function LocationScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState('');
  const session = useQuery({ queryKey: ['session', id], queryFn: () => api.session(id) });
  const locations = useQuery({ queryKey: ['locations'], queryFn: () => api.locations() });
  const choose = useMutation({
    mutationFn: (locationId: string) => api.setLocation(id, locationId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['session', id] });
      router.back();
    },
  });

  const current = session.data?.location?.id;
  const items = (locations.data?.items ?? []).filter((l) => l.name.toLowerCase().includes(search.trim().toLowerCase()));
  return (
    <View style={styles.screen}>
      <Text style={ui.sub}>Tip: scanning a location&apos;s label on the door switches to it too.</Text>
      <TextInput
        accessibilityLabel="Search locations"
        placeholder="Search locations"
        placeholderTextColor={colors.muted}
        value={search}
        onChangeText={setSearch}
        style={ui.input}
      />
      {choose.error ? (
        <Message text={choose.error instanceof ApiError ? choose.error.message : 'Could not change the location.'} />
      ) : null}
      <FlatList
        data={items}
        keyExtractor={(l) => l.id}
        contentContainerStyle={{ gap: 8, paddingBottom: 24 }}
        ListEmptyComponent={<Text style={ui.sub}>{locations.isLoading ? 'Loading…' : 'No locations found.'}</Text>}
        renderItem={({ item }) => (
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ selected: item.id === current }}
            disabled={choose.isPending}
            onPress={() => choose.mutate(item.id)}
            style={[ui.card, item.id === current && styles.current]}>
            <Text style={ui.title}>{item.name}</Text>
            {item.id === current ? <Text style={[ui.sub, { color: colors.accent }]}>Counting here now</Text> : null}
          </Pressable>
        )}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, padding: 16, gap: 12, backgroundColor: colors.background },
  current: { borderWidth: 2, borderColor: colors.accent, borderRadius: radius.medium },
});
