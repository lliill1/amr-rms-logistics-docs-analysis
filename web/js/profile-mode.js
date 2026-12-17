// Выбранный пользователем профиль аналитики. Хранится локально в браузере.
export const PROFILE_STORAGE_KEY = 'da.profile';
export const PROFILES = Object.freeze({ RMS: 'rms', GENERAL: 'general' });

export function getProfile() {
  try { return localStorage.getItem(PROFILE_STORAGE_KEY) === PROFILES.GENERAL ? PROFILES.GENERAL : PROFILES.RMS; }
  catch { return PROFILES.RMS; }
}

export function setProfile(profile) {
  if (!Object.values(PROFILES).includes(profile)) throw new Error(`Неизвестный режим аналитики: ${profile}`);
  try { localStorage.setItem(PROFILE_STORAGE_KEY, profile); }
  catch { /* приватный режим браузера: текущая вкладка всё равно переключится */ }
  return profile;
}

export function isProfileAllowed(route, profile = getProfile()) {
  return !route.profiles || route.profiles.includes(profile);
}
