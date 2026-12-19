import { GoogleAuth } from 'google-auth-library'

const auth = new GoogleAuth({ scopes: ['https://www.googleapis.com/auth/cloud-translation'] })
const endpoint = 'https://translation.googleapis.com/language/translate/v2'

/** Use the same Basic Translation REST API without installing the unused v3/gRPC SDK. */
export async function googleTranslate(texts: string[], targetLang: string, sourceLang?: string, format: 'text' | 'html' = 'text'): Promise<string[]> {
  const response = await auth.request<{ data: { translations: Array<{ translatedText: string }> } }>({
    url: endpoint,
    method: 'POST',
    timeout: 60_000,
    data: { q: texts, target: targetLang, format, ...(sourceLang ? { source: sourceLang } : {}) },
  })
  const translations = response.data.data.translations
  if (!Array.isArray(translations) || translations.length !== texts.length || translations.some(item => typeof item.translatedText !== 'string')) {
    throw new Error('Invalid translation response')
  }
  return translations.map(item => item.translatedText)
}

export async function googleDetectLanguage(text: string): Promise<{ language: string; confidence: number }> {
  const response = await auth.request<{ data: { detections: Array<Array<{ language: string; confidence?: number }>> } }>({
    url: endpoint + '/detect',
    method: 'POST',
    timeout: 60_000,
    data: { q: text.slice(0, 500) },
  })
  const detection = response.data.data.detections?.[0]?.[0]
  if (!detection?.language) throw new Error('Invalid language detection response')
  return { language: detection.language, confidence: detection.confidence ?? 0 }
}
