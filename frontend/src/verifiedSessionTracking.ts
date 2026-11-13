/** Persist a review snapshot, or verify that its prior snapshot was removed. */
export function storeReview(key:string,value:unknown|null):boolean {
  try {
    if (value === null) {
      sessionStorage.removeItem(key)
      return sessionStorage.getItem(key) === null
    }
    const encoded=JSON.stringify(value)
    sessionStorage.setItem(key,encoded)
    return sessionStorage.getItem(key) === encoded
  } catch { return false }
}
