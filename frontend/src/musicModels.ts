export const musicModels: Readonly<Record<string, string>> = {
  'yue2-3b-q8_0': 'YuE2 · Q8',
  'yue2-3b-q5_k_m': 'YuE2 · Q5',
  'yue2-3b-q6_k': 'YuE2 · Q6',
  'acestep-v15-turbo': 'ACE-Step 1.5 Turbo',
}

export function musicModelLabel(id: string) {
  return Object.hasOwn(musicModels, id) ? musicModels[id] : id
}
