import type { CSSProperties } from 'react';
import './brand.css';

export const BRAND_NAME = 'Moss Agent';

type BrandLogoProps = {
  variant?: 'horizontal' | 'icon' | 'stacked';
  height?: number;
  surface?: 'plain' | 'plate';
  label?: string;
  className?: string;
};

export function BrandLogo({
  variant = 'horizontal', height = 26, surface = 'plain',
  label = BRAND_NAME, className = '',
}: BrandLogoProps) {
  const style = { '--sz-h': height + 'px' } as CSSProperties;
  return (
    <span role="img" aria-label={label} style={style}
      className={`sz-brand sz-brand--${variant} sz-brand--${surface} ${className}`}>
      <span className="sz-brand__icon" aria-hidden="true" />
      {variant !== 'icon' && <span className="sz-brand__word">{label}</span>}
    </span>
  );
}
