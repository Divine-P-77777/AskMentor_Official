"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { supabase } from "@/lib/supabase";
import { useToast } from "@/hooks/useToast";
import { Loader } from "@/components/ui/Loader";
import { ArrowLeft, ArrowRight, Eye, EyeOff, Lock, CheckCircle2 } from "lucide-react";

export default function ResetPasswordPage() {
  const router = useRouter();
  const { showError, showSuccess } = useToast();

  const [checkingSession, setCheckingSession] = useState(true);
  const [hasRecoverySession, setHasRecoverySession] = useState(false);
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [isUpdating, setIsUpdating] = useState(false);
  const [isDone, setIsDone] = useState(false);

  useEffect(() => {
    let active = true;

    const { data: { subscription } } = supabase.auth.onAuthStateChange((event, session) => {
      if (!active) return;
      if (event === "PASSWORD_RECOVERY" || (event === "SIGNED_IN" && session)) {
        setHasRecoverySession(true);
        setCheckingSession(false);
      }
    });

    const initRecovery = async () => {
      try {
        const params = new URLSearchParams(window.location.search);
        const code = params.get("code");

        if (code) {
          const { data, error } = await supabase.auth.exchangeCodeForSession(code);
          if (!error && data.session && active) {
            setHasRecoverySession(true);
            setCheckingSession(false);
            return;
          }
        }

        const { data: { session } } = await supabase.auth.getSession();
        if (active) {
          setHasRecoverySession(Boolean(session));
          setCheckingSession(false);
        }
      } catch {
        if (active) {
          setHasRecoverySession(false);
          setCheckingSession(false);
        }
      }
    };

    initRecovery();

    return () => {
      active = false;
      subscription.unsubscribe();
    };
  }, []);

  const handleUpdatePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password.length < 6) {
      showError("Password must be at least 6 characters.");
      return;
    }
    if (password !== confirmPassword) {
      showError("Passwords do not match.");
      return;
    }

    setIsUpdating(true);
    try {
      const { error } = await supabase.auth.updateUser({ password });
      if (error) throw error;

      setIsDone(true);
      showSuccess("Password updated! Please sign in with your new password.");
      await supabase.auth.signOut();
      setTimeout(() => router.push("/signin"), 1500);
    } catch (err: any) {
      showError(err.message || "Failed to update password. The link may have expired.");
    } finally {
      setIsUpdating(false);
    }
  };

  if (checkingSession) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50">
        <Loader size="40" color="#f97316" />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gray-50 flex items-center justify-center px-4 py-10">
      <div className="w-full max-w-md bg-white rounded-[2rem] shadow-[0_30px_80px_rgba(0,0,0,0.06)] border border-gray-100 p-8 space-y-6">
        <Link
          href="/signin"
          className="inline-flex items-center gap-2 text-gray-400 hover:text-gray-900 transition-colors group"
        >
          <ArrowLeft size={16} className="group-hover:-translate-x-1 transition-transform" />
          <span className="text-sm font-medium">Back to Sign In</span>
        </Link>

        <div>
          <h1 className="text-3xl font-black text-gray-900 mb-1 tracking-tight">Set New Password</h1>
          <p className="text-gray-400 text-sm font-medium">
            Choose a strong password for your AskMentor account.
          </p>
        </div>

        {isDone ? (
          <div className="bg-green-50 border border-green-200 rounded-2xl p-5 space-y-2">
            <div className="flex items-center gap-2 text-green-700 font-bold">
              <CheckCircle2 size={20} />
              <span>Password updated</span>
            </div>
            <p className="text-sm text-green-700">Redirecting you to Sign In...</p>
          </div>
        ) : !hasRecoverySession ? (
          <div className="bg-orange-50 border border-orange-200 rounded-2xl p-5 space-y-3">
            <p className="text-sm text-gray-700 font-medium">
              This password reset link is invalid or has expired. Please request a new reset link from the Sign In page.
            </p>
            <Link
              href="/signin"
              className="w-full h-12 bg-gray-900 text-white font-bold rounded-2xl flex items-center justify-center hover:bg-orange-500 transition-all"
            >
              Go to Sign In
            </Link>
          </div>
        ) : (
          <form onSubmit={handleUpdatePassword} className="space-y-4">
            <div className="relative group">
              <Lock size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-gray-300 group-focus-within:text-orange-400 transition-colors" />
              <input
                type={showPassword ? "text" : "password"}
                placeholder="New password (min 6 characters)"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={6}
                className="w-full h-13 bg-gray-50 border-2 border-gray-100 rounded-2xl pl-11 pr-12 text-gray-900 placeholder:text-gray-300 font-medium focus:outline-none focus:border-orange-400 focus:bg-white transition-all"
              />
              <button
                type="button"
                onClick={() => setShowPassword(!showPassword)}
                className="absolute right-4 top-1/2 -translate-y-1/2 text-gray-300 hover:text-gray-600 transition-colors"
              >
                {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
              </button>
            </div>

            <div className="relative group">
              <Lock size={18} className="absolute left-4 top-1/2 -translate-y-1/2 text-gray-300 group-focus-within:text-orange-400 transition-colors" />
              <input
                type={showPassword ? "text" : "password"}
                placeholder="Confirm new password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                required
                minLength={6}
                className="w-full h-13 bg-gray-50 border-2 border-gray-100 rounded-2xl pl-11 pr-4 text-gray-900 placeholder:text-gray-300 font-medium focus:outline-none focus:border-orange-400 focus:bg-white transition-all"
              />
            </div>

            <button
              type="submit"
              disabled={isUpdating || !password || !confirmPassword}
              className="w-full h-13 bg-gray-900 text-white font-bold rounded-2xl flex items-center justify-center gap-2 hover:bg-orange-500 transition-all active:scale-[0.98] disabled:opacity-40 disabled:cursor-not-allowed group cursor-pointer"
            >
              {isUpdating ? (
                <Loader size="22" color="white" />
              ) : (
                <>
                  Update Password
                  <ArrowRight size={18} className="group-hover:translate-x-1 transition-transform" />
                </>
              )}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
