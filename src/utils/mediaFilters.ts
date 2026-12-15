import { Movie } from '../types/movie';
import { Serie } from '../types/serie';

export type MediaItem = Movie | Serie;

export type MediaFilter =
  | 'all'
  | 'in_progress'
  | 'completed'
  | 'not_started'
  | 'movies'
  | 'series';

export type MediaSort = 'recent' | 'name_asc' | 'name_desc' | 'release_desc';

export const MEDIA_FILTERS: { key: MediaFilter; label: string }[] = [
  { key: 'all', label: 'Todos' },
  { key: 'in_progress', label: 'Em andamento' },
  { key: 'completed', label: 'Completos' },
  { key: 'not_started', label: 'Não iniciados' },
  { key: 'movies', label: 'Filmes' },
  { key: 'series', label: 'Séries' },
];

export const MEDIA_SORTS: { key: MediaSort; label: string }[] = [
  { key: 'recent', label: 'Recentes' },
  { key: 'name_asc', label: 'Nome (A-Z)' },
  { key: 'name_desc', label: 'Nome (Z-A)' },
  { key: 'release_desc', label: 'Lançamento' },
];

export function getMediaTitle(item: MediaItem): string {
  return item.media_type === 'movie'
    ? (item as Movie).title || ''
    : (item as Serie).name || '';
}

export function getMediaDate(item: MediaItem): string {
  return item.media_type === 'movie'
    ? (item as Movie).release_date || ''
    : (item as Serie).air_date || '';
}

export function getSerieStatus(
  serie: Serie
): 'not_started' | 'in_progress' | 'completed' {
  const progress = serie.current_progress || { season: 1, episode: 0 };
  const seasons = serie.seasons || [];

  if (seasons.length === 0 || (progress.season === 1 && progress.episode === 0)) {
    return 'not_started';
  }

  const totalEpisodes = seasons.reduce((acc, eps) => acc + eps, 0);
  if (totalEpisodes === 0) return 'not_started';

  let watchedEpisodes = 0;
  for (let i = 0; i < progress.season - 1; i++) {
    watchedEpisodes += seasons[i] || 0;
  }
  watchedEpisodes += progress.episode;

  return watchedEpisodes >= totalEpisodes ? 'completed' : 'in_progress';
}

export function filterAndSortMedia(
  items: MediaItem[],
  filter: MediaFilter,
  sort: MediaSort
): MediaItem[] {
  const filtered = items.filter((item) => {
    switch (filter) {
      case 'all':
        return true;
      case 'movies':
        return item.media_type === 'movie';
      case 'series':
        return item.media_type === 'tv';
      case 'in_progress':
        return item.media_type === 'tv' && getSerieStatus(item as Serie) === 'in_progress';
      case 'completed':
        return item.media_type === 'tv' && getSerieStatus(item as Serie) === 'completed';
      case 'not_started':
        return item.media_type === 'tv' && getSerieStatus(item as Serie) === 'not_started';
      default:
        return true;
    }
  });

  return [...filtered].sort((a, b) => {
    switch (sort) {
      case 'name_asc':
        return getMediaTitle(a).localeCompare(getMediaTitle(b), 'pt-BR', {
          sensitivity: 'base',
        });
      case 'name_desc':
        return getMediaTitle(b).localeCompare(getMediaTitle(a), 'pt-BR', {
          sensitivity: 'base',
        });
      case 'release_desc':
        return getMediaDate(b).localeCompare(getMediaDate(a));
      case 'recent':
      default:
        return (b.id || 0) - (a.id || 0);
    }
  });
}
