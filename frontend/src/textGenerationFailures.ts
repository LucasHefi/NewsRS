export const failures: Record<string, string> = {
  configuration: 'Zkontrolujte adresu, model a limity.', network: 'Ke službě se nelze připojit.',
  timeout: 'Služba neodpověděla v časovém limitu. Její vlastní výpočet může pokračovat.',
  authentication: 'Služba odmítla přístup. Zkontrolujte klíč a oprávnění.', rate_limit: 'Služba je momentálně vytížená.',
  credential_missing: 'Nejprve uložte klíč poskytovatele v Nastavení.', credential_unavailable: 'Systémovou klíčenku nelze otevřít.',
  remote: 'Služba nevrátila úplný platný text.', source_changed: 'Některý zdroj se změnil, byl odmítnut nebo odložen; výsledek se neuložil ani při jeho pozdějším opětovném výběru.',
  invalid_output: 'Vygenerovaný text je pro editor příliš dlouhý.',
  incomplete: 'Model nedokončil odpověď v nastaveném limitu. Zkuste vyšší limit nebo kratší zadání.',
  refused: 'Model odmítl odpovědět na toto zadání.',
}

