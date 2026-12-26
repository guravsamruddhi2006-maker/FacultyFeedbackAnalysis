import { lazy, Suspense } from "react";
import { BrowserRouter, Link, Navigate, Route, Routes } from "react-router-dom";

import { AppLayout } from "@/components/Layout";
import { PwaManager } from "@/components/PwaManager";
import { ProtectedRoute, homeForRole } from "@/components/ProtectedRoute";
import { AuthProvider, useAuth } from "@/context/AuthContext";
import { ToastProvider } from "@/context/ToastContext";
import { AdminSetupPage, LoginPage, RegisterPage } from "@/pages/AuthPages";
import { ForgotPasswordPage, ResetPasswordPage } from "@/pages/PasswordResetPages";
import { Card, CardContent, LoadingBlock } from "@/components/ui";

const AdminDashboard = lazy(() => import("@/pages/admin/AdminDashboard").then((module) => ({ default: module.AdminDashboard })));
const AdminManagement = lazy(() => import("@/pages/admin/AdminManagement").then((module) => ({ default: module.AdminManagement })));
const AdminDataLifecycle = lazy(() => import("@/pages/admin/AdminDataLifecycle").then((module) => ({ default: module.AdminDataLifecycle })));
const AdminRosters = lazy(() => import("@/pages/admin/AdminRosters").then((module) => ({ default: module.AdminRostersPage })));
const AdminFacultyAssignments = lazy(() => import("@/pages/admin/AdminFacultyAssignments").then((module) => ({ default: module.AdminFacultyAssignments })));
const AdminPerformanceReports = lazy(() => import("@/pages/admin/FacultyPerformanceReports").then((module) => ({ default: module.AdminFacultyPerformanceReports })));
const FacultyDashboard = lazy(() => import("@/pages/faculty/FacultyDashboard").then((module) => ({ default: module.FacultyDashboard })));
const FacultyCommentsPage = lazy(() => import("@/pages/faculty/FacultyDashboard").then((module) => ({ default: module.FacultyCommentsPage })));
const FacultyCompletion = lazy(() => import("@/pages/faculty/FacultyCompletion").then((module) => ({ default: module.FacultyCompletionPage })));
const FacultyProfile = lazy(() => import("@/pages/faculty/FacultyProfile").then((module) => ({ default: module.FacultyProfilePage })));
const FacultySubjects = lazy(() => import("@/pages/faculty/FacultySubjects").then((module) => ({ default: module.FacultySubjectsPage })));
const FeedbackFormPage = lazy(() => import("@/pages/student/FeedbackForm").then((module) => ({ default: module.FeedbackFormPage })));
const StudentDashboard = lazy(() => import("@/pages/student/StudentDashboard").then((module) => ({ default: module.StudentDashboard })));

function HomeRedirect() {
  const { user, loading } = useAuth();

  if (loading) return <LoadingBlock label="Checking your session…" />;
  return <Navigate to={user ? homeForRole(user.role) : "/login"} replace />;
}

function NotFoundPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-background p-6">
      <Card className="w-full max-w-lg">
        <CardContent className="space-y-4 p-8 text-center">
          <p className="text-sm font-semibold uppercase tracking-wide text-primary">404</p>
          <h1 className="text-2xl font-semibold text-slate-900">Page not found</h1>
          <p className="text-sm text-slate-600">The page you requested does not exist.</p>
          <Link
            to="/"
            className="inline-flex h-10 items-center justify-center rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground shadow-sm hover:bg-[hsl(222_47%_14%)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
          >
            Return to FacultyInsight
          </Link>
        </CardContent>
      </Card>
    </main>
  );
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomeRedirect />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route path="/register/student" element={<RegisterPage kind="student" />} />
      <Route path="/register/faculty" element={<RegisterPage kind="faculty" />} />
      <Route path="/setup" element={<AdminSetupPage />} />
      <Route path="/setup/admin" element={<AdminSetupPage />} />

      <Route element={<ProtectedRoute><AppLayout /></ProtectedRoute>}>
        <Route
          path="/admin"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminDashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/analytics"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminDashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/faculty"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminManagement section="faculty" />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/students"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminManagement section="students" />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/lifecycle"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminDataLifecycle />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/rosters"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminRosters />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/assignments"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminFacultyAssignments />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/catalog"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminManagement section="catalog" />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/admins"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminManagement section="admins" />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/audit"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminManagement section="audit" />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/reports"
          element={
            <ProtectedRoute roles={["admin"]}>
              <AdminPerformanceReports />
            </ProtectedRoute>
          }
        />
        <Route
          path="/faculty"
          element={
            <ProtectedRoute roles={["faculty"]}>
              <FacultyDashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/faculty/completion"
          element={
            <ProtectedRoute roles={["faculty"]}>
              <FacultyCompletion />
            </ProtectedRoute>
          }
        />
        <Route
          path="/faculty/subjects"
          element={
            <ProtectedRoute roles={["faculty"]}>
              <FacultySubjects />
            </ProtectedRoute>
          }
        />
        <Route
          path="/faculty/profile"
          element={
            <ProtectedRoute roles={["faculty"]}>
              <FacultyProfile />
            </ProtectedRoute>
          }
        />
        <Route
          path="/faculty/comments"
          element={
            <ProtectedRoute roles={["faculty"]}>
              <FacultyCommentsPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/student"
          element={
            <ProtectedRoute roles={["student"]}>
              <StudentDashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/student/feedback/:offeringId"
          element={
            <ProtectedRoute roles={["student"]}>
              <FeedbackFormPage />
            </ProtectedRoute>
          }
        />
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ToastProvider>
          <Suspense fallback={<LoadingBlock label="Loading your workspace…" />}>
            <AppRoutes />
          </Suspense>
          <PwaManager />
        </ToastProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}