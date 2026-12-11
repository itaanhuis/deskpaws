export type Animal = 'dog' | 'cat';
export type Persona = 'adam' | 'eva';

export interface Palette {
  fur: string;
  furDark: string;
  belly: string;
  ear: string;
  earInner: string;
  nose: string;
  iris: string;
  accent: string;
  accent2: string;
  cheek: string;
  outline: string;
}

/** Four original characters: Dog/Cat × Adam (blue accents) / Eva (pink & violet accents). */
export const PALETTES: Record<`${Animal}-${Persona}`, Palette> = {
  'dog-adam': {
    fur: '#C98B4F', furDark: '#8E5A2E', belly: '#F4DDBA', ear: '#7A4A24', earInner: '#9C6535',
    nose: '#33241C', iris: '#3B2414', accent: '#2F6FDB', accent2: '#FFD54A', cheek: '#F2A7A0', outline: '#5C3A1E',
  },
  'dog-eva': {
    fur: '#F1DEC4', furDark: '#B7804F', belly: '#FFF8EC', ear: '#A8693B', earInner: '#C88A58',
    nose: '#4A3428', iris: '#4A2C18', accent: '#E0569B', accent2: '#FFFFFF', cheek: '#F6A3B8', outline: '#8A5B35',
  },
  'cat-adam': {
    fur: '#8F9AA7', furDark: '#5D6774', belly: '#E6EAEE', ear: '#6E7884', earInner: '#F3B6C2',
    nose: '#E58FA5', iris: '#6BAA3C', accent: '#2F6FDB', accent2: '#FFC93C', cheek: '#F3B6C2', outline: '#434B55',
  },
  'cat-eva': {
    fur: '#F2A65A', furDark: '#C8702F', belly: '#FFF1E0', ear: '#D9843F', earInner: '#F7C1CC',
    nose: '#E58FA5', iris: '#2E8A6A', accent: '#9B59D0', accent2: '#FFFFFF', cheek: '#F7A9B8', outline: '#94531F',
  },
};

export const AVATARS: Array<{ animal: Animal; persona: Persona; label: string }> = [
  { animal: 'dog', persona: 'adam', label: 'Dog – Adam' },
  { animal: 'dog', persona: 'eva', label: 'Dog – Eva' },
  { animal: 'cat', persona: 'adam', label: 'Cat – Adam' },
  { animal: 'cat', persona: 'eva', label: 'Cat – Eva' },
];
