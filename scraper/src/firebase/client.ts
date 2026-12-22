import { initializeApp, cert, getApps, App } from 'firebase-admin/app';
import { getFirestore, Firestore } from 'firebase-admin/firestore';
import { getStorage, Storage } from 'firebase-admin/storage';
import { config } from '../config.js';

let app: App | null = null;
let db: Firestore | null = null;
let storage: Storage | null = null;

export function initializeFirebase(): App {
  if (getApps().length > 0) {
    app = getApps()[0];
    return app;
  }

  app = initializeApp({
    credential: cert({
      projectId: config.firebase.projectId,
      clientEmail: config.firebase.clientEmail,
      privateKey: config.firebase.privateKey,
    }),
    storageBucket: config.firebase.storageBucket,
  });

  return app;
}

export function getDb(): Firestore {
  if (!db) {
    if (!app) {
      initializeFirebase();
    }
    db = getFirestore();
  }
  return db;
}

export function getStorageInstance(): Storage {
  if (!storage) {
    if (!app) {
      initializeFirebase();
    }
    storage = getStorage();
  }
  return storage;
}

export function getBucket() {
  return getStorageInstance().bucket();
}

export async function testFirebaseConnection(): Promise<boolean> {
  try {
    const firestore = getDb();
    await firestore.collection('_test').doc('connection').get();
    return true;
  } catch (error) {
    console.error('Firebase connection test failed:', error);
    return false;
  }
}
