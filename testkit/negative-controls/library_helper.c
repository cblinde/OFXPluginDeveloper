/* SPDX-License-Identifier: BSD-3-Clause
 *
 * The library beside stub_bad_deps.c, built as a real shared object and then
 * replaced with a file that is not one. The module imports this symbol, so its
 * absence - or its corruption - is what makes the module unloadable; without
 * that import the control would pass for the wrong reason.
 */
#if defined(_WIN32)
__declspec(dllexport)
#endif
int ofx_testkit_helper(void) { return 42; }

/* The two exports every module build in this directory passes to /EXPORT. This
 * file is not a plug-in; the definitions only satisfy the linker so the library
 * can be built by the same subroutine the stubs use. */
int OfxGetNumberOfPlugins(void) { return 0; }
void *OfxGetPlugin(int index) { (void)index; return 0; }
