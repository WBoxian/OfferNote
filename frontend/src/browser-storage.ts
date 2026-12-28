// null is a missing key. undefined means the browser denied access.
export function readLocal(key: string) {
  try {
    return localStorage.getItem(key)
  } catch {
    return undefined
  }
}

export function saveLocal(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
    return true
  } catch {
    return false
  }
}
