import 'package:flutter/material.dart';

import 'api.dart';
import 'app.dart';
import 'files_web.dart';
import 'store.dart';

void main() => runApp(FormsApp(Store(Api(), WebFiles())..start()));
