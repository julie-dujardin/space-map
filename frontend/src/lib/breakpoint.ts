/**
 * Tailwind's `md` as a media query: phone layout under it, desktop from it up.
 * Script asks for the phone as the negation, so no width falls between the
 * two. In rem, as Tailwind's own is, so both follow the browser's font size.
 */
export const MD_UP = '(min-width: 48rem)';
