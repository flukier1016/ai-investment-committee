/** 存在浏览器里的几项偏好。站点存储被禁用时（隐私设置、内嵌页）读写都会抛错：当作没存过，页面照常打开。 */
export function stored(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

/** value 为 null 就是删掉。存不进去时，改动只在这次访问里有效。 */
export function store(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch { /* 见上 */ }
}
