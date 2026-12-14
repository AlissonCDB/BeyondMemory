import React from 'react';
import { View, Text, Image, ScrollView, TouchableOpacity } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { Ionicons } from '@expo/vector-icons';

import { Movie } from '../src/types/movie';
import { Serie } from '../src/types/serie';
import { tmdbService } from '../src/database/services/tmdbService';

export default function MediaDetailsScreen() {
  const router = useRouter();
  const { item } = useLocalSearchParams<{ item?: string }>();

  let media: (Movie | Serie) | null = null;
  if (item) {
    try {
      media = JSON.parse(item) as Movie | Serie;
    } catch {
      media = null;
    }
  }

  if (!media) {
    return (
      <SafeAreaView className="flex-1 bg-color1 justify-center items-center px-6">
        <Ionicons name="alert-circle-outline" size={48} color="#696758" />
        <Text className="text-lg font-bold text-color5 mt-4 text-center">
          Não foi possível carregar os detalhes desta obra.
        </Text>
        <TouchableOpacity
          onPress={() => router.back()}
          className="mt-6 bg-color5 px-6 py-3 rounded-2xl"
        >
          <Text className="text-color1 font-bold">Voltar</Text>
        </TouchableOpacity>
      </SafeAreaView>
    );
  }

  const isMovie = media.media_type === 'movie';
  const movie = isMovie ? (media as Movie) : null;
  const serie = !isMovie ? (media as Serie) : null;

  const title = movie ? movie.title : serie?.name || 'Sem título';
  const dateString = movie ? movie.release_date : serie?.air_date;
  const formattedYear = dateString ? dateString.split('-')[0] : 'N/A';
  const posterUrl = tmdbService.getImageUrl(media.image);

  const seasons = serie?.seasons || [];
  const totalSeasons = seasons.length;
  const totalEpisodes = seasons.reduce((acc, eps) => acc + eps, 0);
  const progress = serie?.current_progress || { season: 1, episode: 0 };

  let watchedEpisodes = 0;
  if (serie && totalSeasons > 0 && !(progress.season === 1 && progress.episode === 0)) {
    for (let i = 0; i < progress.season - 1; i++) {
      watchedEpisodes += seasons[i] || 0;
    }
    watchedEpisodes += progress.episode;
  }

  const progressPercentage =
    totalEpisodes > 0 ? Math.min(Math.floor((watchedEpisodes / totalEpisodes) * 100), 100) : 0;

  return (
    <SafeAreaView className="flex-1 bg-color1" edges={['top', 'bottom']}>
      {/* Barra superior */}
      <View className="px-5 py-3 flex-row items-center justify-between">
        <TouchableOpacity
          onPress={() => router.back()}
          activeOpacity={0.8}
          className="w-10 h-10 bg-white rounded-2xl items-center justify-center shadow-sm border border-slate-200"
        >
          <Ionicons name="arrow-back" size={20} color="#36393b" />
        </TouchableOpacity>

        <Text className="text-sm font-bold text-color3 uppercase tracking-widest">
          {isMovie ? 'Detalhes do Filme' : 'Detalhes da Série'}
        </Text>

        <View className="w-10" />
      </View>

      <ScrollView
        className="flex-1"
        contentContainerStyle={{ paddingHorizontal: 20, paddingBottom: 40, paddingTop: 10 }}
        showsVerticalScrollIndicator={false}
      >
        {/* Pôster em destaque */}
        <View className="items-center mb-6">
          <View className="w-56 h-80 rounded-3xl overflow-hidden shadow-md bg-slate-200 border border-slate-200">
            <Image
              source={{ uri: posterUrl }}
              className="w-full h-full"
              resizeMode="cover"
            />
          </View>
        </View>

        {/* Cartão de informações principais */}
        <View className="bg-white rounded-3xl p-5 shadow-sm border border-slate-200 mb-5">
          <View className="flex-row flex-wrap gap-2 mb-3">
            <View className="bg-slate-100 px-3 py-1 rounded-lg">
              <Text className="text-xs font-bold text-slate-600 uppercase tracking-wider">
                {isMovie ? 'Filme' : 'Série'}
              </Text>
            </View>
            <View className="bg-slate-100 px-3 py-1 rounded-lg">
              <Text className="text-xs font-bold text-slate-600 uppercase tracking-wider">
                Ano: {formattedYear}
              </Text>
            </View>
            <View className="bg-slate-100 px-3 py-1 rounded-lg">
              <Text className="text-xs font-bold text-slate-600 uppercase tracking-wider">
                TMDB #{media.api_id}
              </Text>
            </View>
          </View>

          <Text className="text-2xl font-extrabold text-slate-800 leading-tight mb-3">
            {title}
          </Text>

          <View className="flex-row items-center">
            <Ionicons name="calendar-outline" size={16} color="#64748b" />
            <Text className="text-sm text-slate-500 ml-2 font-medium">
              {isMovie ? 'Data de lançamento: ' : 'Data de estreia: '}
              {dateString || 'Não informada'}
            </Text>
          </View>
        </View>

        {/* Progresso e temporadas (apenas para séries) */}
        {serie && (
          <View className="bg-white rounded-3xl p-5 shadow-sm border border-slate-200">
            <Text className="text-base font-extrabold text-slate-800 mb-3">
              Seu Progresso
            </Text>

            <View className="flex-row items-center justify-between mb-2">
              <Text className="text-sm font-bold text-blue-600">
                {progress.season === 1 && progress.episode === 0
                  ? 'Não iniciada'
                  : `Temporada ${progress.season} • Episódio ${progress.episode}`}
              </Text>
              <Text className="text-xs font-bold text-slate-500">
                {watchedEpisodes}/{totalEpisodes} episódios ({progressPercentage}%)
              </Text>
            </View>

            <View className="h-3 bg-slate-100 rounded-full overflow-hidden mb-5">
              <View
                className={`h-full rounded-full ${
                  progressPercentage >= 100 ? 'bg-emerald-500' : 'bg-blue-500'
                }`}
                style={{ width: `${progressPercentage}%` }}
              />
            </View>

            <Text className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-3">
              Temporadas ({totalSeasons})
            </Text>

            <View className="gap-2">
              {seasons.map((episodeCount, index) => {
                const seasonNumber = index + 1;
                const isCurrent =
                  progress.episode > 0 && progress.season === seasonNumber;

                return (
                  <View
                    key={seasonNumber}
                    className={`flex-row items-center justify-between px-4 py-3 rounded-2xl border ${
                      isCurrent
                        ? 'bg-blue-50 border-blue-200'
                        : 'bg-slate-50 border-slate-100'
                    }`}
                  >
                    <Text
                      className={`text-sm font-bold ${
                        isCurrent ? 'text-blue-700' : 'text-slate-700'
                      }`}
                    >
                      Temporada {seasonNumber}
                    </Text>
                    <Text className="text-xs font-semibold text-slate-500">
                      {episodeCount} {episodeCount === 1 ? 'episódio' : 'episódios'}
                    </Text>
                  </View>
                );
              })}
            </View>
          </View>
        )}
      </ScrollView>
    </SafeAreaView>
  );
}
