export function poolDetailsHref(name: string): string {
  return `#/pools?${new URLSearchParams({ pool: name })}`;
}
