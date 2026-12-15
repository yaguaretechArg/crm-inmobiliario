"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/** The slice of the browser's speech recognition that we use (not in lib.dom yet). */
type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((e: { resultIndex: number; results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/** What to tell the person when the microphone fails, in Spanish. */
export function dictationErrorMessage(code: string): string {
  if (code === "not-allowed" || code === "service-not-allowed") return "No pudimos usar el micrófono. Revisá el permiso del navegador.";
  if (code === "no-speech") return "No escuchamos nada. Probá de nuevo.";
  if (code === "audio-capture") return "No encontramos un micrófono.";
  if (code === "network") return "El dictado necesita conexión. Probá de nuevo.";
  return "No pudimos dictar. Escribí el texto a mano.";
}

/**
 * Dictation with the browser's own speech recognition (Spanish). `onText` gets each finished phrase.
 * Where the browser has none (Firefox), `supported` is false and the button should say so.
 */
export function useDictation(onText: (phrase: string) => void) {
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  /** What is being heard right now and is not final yet; shown live so the person sees it works. */
  const [interim, setInterim] = useState("");
  const rec = useRef<Recognition | null>(null);
  const cb = useRef(onText);
  useEffect(() => {
    cb.current = onText;
  }, [onText]);
  useEffect(() => () => rec.current?.stop(), []);

  const supported = recognitionCtor() !== null;

  const toggle = useCallback(() => {
    if (rec.current) {
      rec.current.stop();
      return;
    }
    const Ctor = recognitionCtor();
    if (!Ctor) return setError("Tu navegador no permite dictar. Usá el micrófono del teclado del celular o escribí a mano.");
    const r = new Ctor();
    r.lang = "es-AR";
    r.continuous = true;
    r.interimResults = true;
    r.onresult = (e) => {
      let partial = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        if (e.results[i].isFinal) cb.current(e.results[i][0].transcript.trim());
        else partial += e.results[i][0].transcript;
      }
      setInterim(partial.trim());
    };
    r.onerror = (e) => setError(dictationErrorMessage(e.error));
    r.onend = () => {
      rec.current = null;
      setListening(false);
      setInterim("");
    };
    setError(null);
    rec.current = r;
    setListening(true);
    r.start();
  }, []);

  return { supported, listening, interim, error, toggle };
}
