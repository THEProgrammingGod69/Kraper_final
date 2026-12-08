const KEY = 'kraper.guest-id';

/** Anonymous id for guest mode. Generated once per browser, kept in localStorage. */
export function guestId(): string {
  if (typeof window === 'undefined') return '';
  let id = window.localStorage.getItem(KEY);
  if (!id || !/^[0-9a-f-]{36}$/i.test(id)) {
    id = crypto.randomUUID();
    window.localStorage.setItem(KEY, id);
  }
  return id;
}
