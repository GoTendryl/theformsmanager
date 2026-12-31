import 'package:flutter/material.dart';

import 'import_view.dart';
import 'store.dart';
import 'widgets.dart';

class FormsApp extends StatelessWidget {
  const FormsApp(this.store, {super.key});
  final Store store;

  static ThemeData _theme(Brightness brightness) => ThemeData(
    colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF1D5C96), brightness: brightness),
    fontFamily: 'Roboto',
    visualDensity: VisualDensity.standard,
  );

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'Forms Manager',
    debugShowCheckedModeBanner: false,
    theme: _theme(Brightness.light),
    darkTheme: _theme(Brightness.dark),
    home: ListenableBuilder(listenable: store, builder: (context, _) => Home(store)),
  );
}

class Home extends StatelessWidget {
  const Home(this.store, {super.key});
  final Store store;

  @override
  Widget build(BuildContext context) {
    final wide = MediaQuery.sizeOf(context).width >= 900;
    final open = store.open;
    final Widget body;
    if (!store.loaded) {
      body = store.messages.isEmpty
          ? const Center(child: CircularProgressIndicator())
          : Center(
              child: FilledButton(onPressed: store.start, child: const Text('Try again')),
            );
    } else if (store.imports.isEmpty && store.sending == 0) {
      body = DropArea(store);
    } else if (wide) {
      body = Row(
        children: [
          SizedBox(width: 300, child: ImportList(store)),
          const VerticalDivider(width: 1),
          Expanded(
            child: open == null ? DropArea(store) : ImportView(store, open, key: ValueKey(open.id)),
          ),
        ],
      );
    } else {
      body = open == null
          ? ImportList(store)
          : ImportView(store, open, key: ValueKey(open.id), onBack: () => store.select(null));
    }
    return PopScope(
      canPop: open == null || wide,
      onPopInvokedWithResult: (popped, _) {
        if (!popped) store.select(null);
      },
      child: Scaffold(
        body: SafeArea(
          child: Stack(
            children: [
              Column(
                children: [
                  if (store.messages.isNotEmpty)
                    Notice(
                      store.messages,
                      icon: Icons.error_outline,
                      onClose: store.dismissMessages,
                    ),
                  Expanded(child: body),
                ],
              ),
              if (store.dragging) const Positioned.fill(child: DropCover()),
            ],
          ),
        ),
      ),
    );
  }
}
