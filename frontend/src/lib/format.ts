const clock = new Intl.DateTimeFormat('id-ID', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Jakarta' });

export function formatTime(value?: string | null) {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime()) ? `${clock.format(date)} WIB` : '–';
}

export const messageOf = (error: unknown) => (error instanceof Error ? error.message : 'Terjadi kesalahan.');
