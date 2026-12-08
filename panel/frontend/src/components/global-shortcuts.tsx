import { useEffect } from 'react';
import { useAppUI } from '@/components/app-ui';

export function GlobalShortcuts() {
  const { openCommandPalette, closeCommandPalette } = useAppUI();
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        const palette = document.querySelector('[data-command-palette]');
        if (palette) closeCommandPalette();
        else openCommandPalette();
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [openCommandPalette, closeCommandPalette]);
  return null;
}
