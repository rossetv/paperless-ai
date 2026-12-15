/**
 * Draws nothing: `AppShell` draws the navigation once, above every screen, so
 * it stays put and its highlight can move as the screens change beneath it.
 * Screens that still hand this to `Page` get no second nav.
 */
export function AppNavBar(): null {
  return null;
}
