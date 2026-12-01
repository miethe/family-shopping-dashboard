import { Textarea } from '@/components/ui/textarea';

export function GiftNotesField({ value, onChange, disabled }: {
  value: string; onChange: (value: string) => void; disabled?: boolean;
}) {
  return <Textarea label="Where it is / notes" placeholder="Add notes about this gift..."
    value={value} onChange={(event) => onChange(event.target.value)} rows={2}
    helperText="Shared with your household and hidden from the recipient until the gift is received."
    disabled={disabled} />;
}
