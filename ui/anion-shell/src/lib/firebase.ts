import { initializeApp } from "firebase/app";
import { getAuth, GoogleAuthProvider, signInWithPopup, signOut as firebaseSignOut, setPersistence, indexedDBLocalPersistence } from "firebase/auth";
import { getFirestore } from "firebase/firestore";

// Firebase project configuration
const firebaseConfig = {
  apiKey: "AIzaSyBTU5K7r2Tx4c9SUdaJspp3VriVzSAiiRY",
  authDomain: "anion-de370.firebaseapp.com",
  projectId: "anion-de370",
  storageBucket: "anion-de370.firebasestorage.app",
  messagingSenderId: "377419834199",
  appId: "1:377419834199:web:e9874dc3922e2016495412",
  measurementId: "G-1XJXJ7T59H"
};

const app = initializeApp(firebaseConfig);
export const auth = getAuth(app);
export const db = getFirestore(app);
setPersistence(auth, indexedDBLocalPersistence).catch(console.error);
const provider = new GoogleAuthProvider();

export const signInWithGoogle = async () => {
  try {
    const result = await signInWithPopup(auth, provider);
    return result.user;
  } catch (error) {
    console.error("Error signing in with Google", error);
    throw error;
  }
};

export const signOut = async () => {
  try {
    await firebaseSignOut(auth);
  } catch (error) {
    console.error("Error signing out", error);
    throw error;
  }
};

